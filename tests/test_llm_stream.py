"""LLMClient.chat_stream 流式调用测试 — text/thought 双通道。

覆盖:
- 纯 text 流 (多 chunk 拼接)
- reasoning_content 推理通道 (含 model_extra 暴露路径)
- <think>/<thinking> 标签跨 chunk 拆分状态机 (标签本身不泄漏)
- usage 收集 + _record_usage 调用
- 熔断 open 时抛 CircuitOpenError; 流中失败按熔断语义计数
- Anthropic 事件式流式 + 无事件流 SDK 的降级路径
- StopIteration.value 返回 dict 的 content/thought/usage 累积
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from advanced_trading_agent.llm.client import (
    CircuitOpenError,
    LLMClient,
    _reset_breakers,
)


@pytest.fixture(autouse=True)
def _isolate_breakers():
    """清空进程级熔断器注册表, 避免跨测试污染 (熔断按 provider 分桶共享)."""
    _reset_breakers()
    yield


def _collect(gen):
    """耗尽生成器, 返回 (yield 事件列表, StopIteration.value dict)。"""
    events = []
    try:
        while True:
            events.append(next(gen))
    except StopIteration as exc:
        return events, exc.value


# ── OpenAI 兼容分支的假对象 ────────────────────────────────────────
def _chunk(
    delta_content="",
    reasoning_content=None,
    usage=None,
    model_extra=None,
    has_choice=True,
):
    class FakeDelta:
        def __init__(self):
            self.content = delta_content
            self.reasoning_content = reasoning_content
            self.model_extra = model_extra

    class FakeChoice:
        def __init__(self):
            self.delta = FakeDelta()

    class FakeChunk:
        def __init__(self):
            self.choices = [FakeChoice()] if has_choice else []
            self.usage = usage

    return FakeChunk()


def _usage_chunk(prompt_tokens, completion_tokens):
    """纯 usage 收尾 chunk (choices=[]), 模拟 OpenAI include_usage 的末 chunk。"""

    class FakeUsage:
        def __init__(self):
            self.prompt_tokens = prompt_tokens
            self.completion_tokens = completion_tokens

    return _chunk(usage=FakeUsage(), has_choice=False)


def _make_openai_client(chunks):
    class FakeCompletions:
        def __init__(self, chunks):
            self.chunks = chunks
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            return iter(self.chunks)

    class FakeChat:
        def __init__(self, chunks):
            self.completions = FakeCompletions(chunks)

    class FakeClient:
        def __init__(self, chunks):
            self.chat = FakeChat(chunks)

    return FakeClient(chunks)


# ── Anthropic 分支的假对象 ─────────────────────────────────────────
def _make_anthropic_client(events):
    class FakeMessages:
        def __init__(self, events):
            self.events = events
            self.calls = []

        def create(self, **params):
            self.calls.append(params)
            return iter(self.events)

    class FakeClient:
        def __init__(self, events):
            self.messages = FakeMessages(events)

    return FakeClient(events)


def _thinking_delta(text):
    return SimpleNamespace(
        type="content_block_delta",
        delta=SimpleNamespace(type="thinking_delta", thinking=text),
    )


def _text_delta(text):
    return SimpleNamespace(
        type="content_block_delta",
        delta=SimpleNamespace(type="text_delta", text=text),
    )


def _message_delta(input_tokens, output_tokens):
    return SimpleNamespace(
        type="message_delta",
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens),
    )


class TestChatStreamOpenAI:
    def test_text_stream_concatenates_chunks(self, monkeypatch):
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai", model="fake-model")
        client._client = _make_openai_client(
            [
                _chunk(delta_content="你好"),
                _chunk(delta_content="，世界"),
                _chunk(delta_content="！"),
            ]
        )

        events, result = _collect(
            client.chat_stream([{"role": "user", "content": "hi"}])
        )

        assert events == [("text", "你好"), ("text", "，世界"), ("text", "！")]
        assert result["content"] == "你好，世界！"
        assert result["thought"] == ""
        assert result["model"] == "fake-model"
        # 流式参数透传
        captured = client._client.chat.completions.calls[0]
        assert captured["stream"] is True
        assert captured["stream_options"] == {"include_usage": True}
        assert captured["temperature"] == 0.1  # 缺省用 self.temperature

    def test_temperature_override(self, monkeypatch):
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai", model="fake-model")
        client._client = _make_openai_client([_chunk(delta_content="ok")])

        _collect(
            client.chat_stream([{"role": "user", "content": "hi"}], temperature=0.7)
        )

        assert client._client.chat.completions.calls[0]["temperature"] == 0.7

    def test_reasoning_content_channel(self, monkeypatch):
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai", model="fake-model")
        client._client = _make_openai_client(
            [
                _chunk(delta_content="回答", reasoning_content="思考中"),
                _chunk(delta_content="内容", reasoning_content="继续思考"),
            ]
        )

        events, result = _collect(
            client.chat_stream([{"role": "user", "content": "hi"}])
        )

        # 同 chunk 内按契约枚举顺序输出: content → reasoning_content
        assert events == [
            ("text", "回答"),
            ("thought", "思考中"),
            ("text", "内容"),
            ("thought", "继续思考"),
        ]
        assert result["content"] == "回答内容"
        assert result["thought"] == "思考中继续思考"

    def test_reasoning_via_model_extra(self, monkeypatch):
        """部分 SDK (如 DeepSeek R1) 经 delta.model_extra 暴露 reasoning_content。"""
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai", model="fake-model")
        client._client = _make_openai_client(
            [_chunk(delta_content="正文", model_extra={"reasoning_content": "推理"})]
        )

        events, result = _collect(
            client.chat_stream([{"role": "user", "content": "hi"}])
        )

        assert ("thought", "推理") in events
        assert result["thought"] == "推理"
        assert result["content"] == "正文"

    def test_think_tag_split_across_chunk_boundary(self, monkeypatch):
        """<think> 标签被劈成两半 (chunk1 以 '<th' 结束), 状态机跨 chunk 拼接。"""
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai", model="fake-model")
        client._client = _make_openai_client(
            [
                _chunk(delta_content="前"),
                _chunk(delta_content="<th"),
                _chunk(delta_content="ink>推理过程"),
                _chunk(delta_content="</think>结论"),
            ]
        )

        events, result = _collect(
            client.chat_stream([{"role": "user", "content": "hi"}])
        )

        assert events == [
            ("text", "前"),
            ("thought", "推理过程"),
            ("text", "结论"),
        ]
        assert result["content"] == "前结论"
        assert result["thought"] == "推理过程"
        # 标签本身不泄漏到输出
        assert all("<" not in piece for _, piece in events)

    def test_thinking_tag_variant(self, monkeypatch):
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai", model="fake-model")
        client._client = _make_openai_client(
            [
                _chunk(delta_content="A<thinki"),
                _chunk(delta_content="ng>推理"),
                _chunk(delta_content="</thinking>B"),
            ]
        )

        events, result = _collect(
            client.chat_stream([{"role": "user", "content": "hi"}])
        )

        assert events == [("text", "A"), ("thought", "推理"), ("text", "B")]
        assert result["content"] == "AB"
        assert result["thought"] == "推理"

    def test_partial_tag_disproven_emitted_as_text(self, monkeypatch):
        """'<th' 后接的不是标签 → 原样作为 text 输出, 不丢字符。"""
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai", model="fake-model")
        client._client = _make_openai_client(
            [_chunk(delta_content="a<th"), _chunk(delta_content="at is not a tag")]
        )

        events, result = _collect(
            client.chat_stream([{"role": "user", "content": "hi"}])
        )

        # 标签被证伪后原样输出 (在疑似标签处拆分, 拼接后不丢字符)
        assert events == [("text", "a"), ("text", "<that is not a tag")]
        assert result["content"] == "a<that is not a tag"

    def test_usage_collected_and_recorded(self, monkeypatch):
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai", model="fake-model")
        client._client = _make_openai_client(
            [
                _chunk(delta_content="hi"),
                _usage_chunk(prompt_tokens=10, completion_tokens=5),
            ]
        )
        client._record_usage = MagicMock()

        events, result = _collect(
            client.chat_stream([{"role": "user", "content": "hi"}])
        )

        assert events == [("text", "hi")]
        assert result["usage"] == {"input_tokens": 10, "output_tokens": 5}
        client._record_usage.assert_called_once_with(input_tokens=10, output_tokens=5)

    def test_stream_options_removed_on_type_error(self, monkeypatch):
        """部分 provider 不认 stream_options → 去掉后重试一次。"""
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)

        class StrictCompletions:
            def __init__(self):
                self.calls = []

            def create(self, **kwargs):
                self.calls.append(kwargs)
                if "stream_options" in kwargs:
                    raise TypeError("unexpected kwarg stream_options")
                return iter([_chunk(delta_content="ok")])

        class StrictChat:
            completions = StrictCompletions()

        class StrictClient:
            chat = StrictChat()

        client = LLMClient(provider="openai", model="fake-model")
        client._client = StrictClient()

        events, result = _collect(
            client.chat_stream([{"role": "user", "content": "hi"}])
        )

        assert events == [("text", "ok")]
        calls = client._client.chat.completions.calls
        assert len(calls) == 2
        assert calls[0]["stream_options"] == {"include_usage": True}
        assert "stream_options" not in calls[1]
        assert calls[1]["stream"] is True


class TestChatStreamCircuitBreaker:
    def test_circuit_open_raises(self, monkeypatch):
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai")
        breaker = client._circuit_breaker
        breaker._failure_count = breaker._failure_threshold
        breaker._state = "open"
        breaker._last_failure_at = time.time()  # 刚失败 → 冷却期内

        with pytest.raises(CircuitOpenError):
            next(client.chat_stream([{"role": "user", "content": "hi"}]))
        assert breaker.metrics["rejected"] == 1

    def test_stream_failure_recorded_by_breaker(self, monkeypatch):
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)

        class BoomStream:
            def __iter__(self):
                yield _chunk(delta_content="hi")
                raise ConnectionError("stream broke mid-way")

        client = LLMClient(provider="openai")
        client._client = _make_openai_client(BoomStream())

        gen = client.chat_stream([{"role": "user", "content": "hi"}])
        assert next(gen) == ("text", "hi")
        with pytest.raises(ConnectionError):
            next(gen)

        assert client._circuit_breaker.metrics["failure"] == 1
        assert client._circuit_breaker.metrics["success"] == 0

    def test_stream_success_resets_breaker(self, monkeypatch):
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai", model="fake-model")
        client._client = _make_openai_client([_chunk(delta_content="ok")])
        breaker = client._circuit_breaker
        breaker._failure_count = 3

        _collect(client.chat_stream([{"role": "user", "content": "hi"}]))

        assert breaker._failure_count == 0
        assert breaker.state == "closed"
        assert breaker.metrics["success"] == 1


class TestChatStreamAnthropic:
    def test_anthropic_event_stream(self, monkeypatch):
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        client = LLMClient(provider="anthropic", model="claude-test")
        client._client = _make_anthropic_client(
            [
                _thinking_delta("想想"),
                _text_delta("你好"),
                _text_delta("世界"),
                _message_delta(input_tokens=12, output_tokens=7),
            ]
        )

        events, result = _collect(
            client.chat_stream(
                [
                    {"role": "system", "content": "你是助手"},
                    {"role": "user", "content": "hi"},
                ]
            )
        )

        assert events == [("thought", "想想"), ("text", "你好"), ("text", "世界")]
        assert result["content"] == "你好世界"
        assert result["thought"] == "想想"
        assert result["usage"] == {"input_tokens": 12, "output_tokens": 7}
        assert client._circuit_breaker.metrics["success"] == 1

        params = client._client.messages.calls[0]
        assert params["stream"] is True
        assert params["model"] == "claude-test"
        assert params["system"] == "你是助手"
        assert params["messages"] == [{"role": "user", "content": "hi"}]

    def test_anthropic_downgrade_when_sdk_lacks_event_stream(self, monkeypatch):
        """旧版 anthropic SDK 不支持事件式流式 → 降级为一次非流式调用。"""
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

        class DowngradeMessages:
            def __init__(self):
                self.calls = []

            def create(self, **params):
                self.calls.append(params)
                if params.get("stream"):
                    raise TypeError("stream not supported by this SDK")
                return SimpleNamespace(
                    content=[
                        SimpleNamespace(type="thinking", thinking="推理"),
                        SimpleNamespace(type="text", text="正文"),
                    ],
                    usage=SimpleNamespace(input_tokens=3, output_tokens=4),
                )

        class FakeClient:
            def __init__(self):
                self.messages = DowngradeMessages()

        client = LLMClient(provider="anthropic", model="claude-test")
        client._client = FakeClient()

        events, result = _collect(
            client.chat_stream([{"role": "user", "content": "hi"}])
        )

        assert events == [("thought", "推理"), ("text", "正文")]
        assert result["content"] == "正文"
        assert result["thought"] == "推理"
        assert result["usage"] == {"input_tokens": 3, "output_tokens": 4}
        assert client._circuit_breaker.metrics["success"] == 1
        # 降级后第二次调用不再带 stream
        assert "stream" not in client._client.messages.calls[1]


def test_chat_stream_native_tool_calls_accumulates_deltas(monkeypatch):
    """ADR-0029: delta.tool_calls 分片跨 chunk 累积 (name/arguments 拼接)."""

    from advanced_trading_agent.llm.client import LLMClient

    class FakeFn:
        def __init__(self, name=None, arguments=None):
            self.name = name
            self.arguments = arguments

    class FakeToolCallDelta:
        def __init__(self, index, tool_id=None, fn=None):
            self.index = index
            self.id = tool_id
            self.function = fn

    class FakeDelta:
        def __init__(self, content="", tool_calls=None):
            self.content = content
            self.reasoning_content = None
            self.model_extra = None
            self.tool_calls = tool_calls

    class FakeChoice:
        def __init__(self, delta):
            self.delta = delta

    class FakeChunk:
        def __init__(self, delta):
            self.choices = [FakeChoice(delta)]
            self.usage = None

    chunks = [
        FakeChunk(FakeDelta(tool_calls=[FakeToolCallDelta(0, "call_1", FakeFn(name="get_sector_rank"))])),
        FakeChunk(FakeDelta(tool_calls=[FakeToolCallDelta(0, None, FakeFn(arguments='{"trade_'))])),
        FakeChunk(FakeDelta(tool_calls=[FakeToolCallDelta(0, None, FakeFn(arguments='date": "2026-08-08"}'))])),
    ]
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = iter(chunks)

    monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
    client = LLMClient(provider="qwen", model="qwen-plus")
    monkeypatch.setattr(client, "_client", mock_client)
    monkeypatch.setattr(client, "model", "qwen-plus")

    events, result = _collect(
        client.chat_stream(
            [{"role": "user", "content": "hi"}],
            tools=[{"type": "function", "function": {"name": "get_sector_rank"}}],
        )
    )
    assert result["tool_calls"] == [
        {
            "id": "call_1",
            "name": "get_sector_rank",
            "arguments": '{"trade_date": "2026-08-08"}',
        }
    ]
    tool_events = [p for k, p in events if k == "tool_call"]
    assert len(tool_events) == 1
    assert tool_events[0]["name"] == "get_sector_rank"
    # 确认 tools 传给底层 create
    _, kwargs = mock_client.chat.completions.create.call_args
    assert kwargs["tools"][0]["function"]["name"] == "get_sector_rank"
