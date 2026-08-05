"""LLM 弹性层测试 — 指数退避重试 + 熔断器。

覆盖:
- retry_with_backoff: 成功 / 耗尽 / 业务错误不重试
- CircuitBreaker: 阈值开 / half_open 恢复 / 状态切换 / 指标
"""

from __future__ import annotations

from unittest.mock import MagicMock

import httpx
import pytest

from advanced_trading_agent.llm import client as client_module
from advanced_trading_agent.llm.client import (
    CircuitBreaker,
    CircuitOpenError,
    LLMClient,
    RETRYABLE_EXCEPTIONS,
    retry_with_backoff,
)


# ── 工具: 不让重试真实等待 ─────────────────────────────────────────
@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch):
    """Stub out time.sleep used by retry_with_backoff; let tests stay fast."""
    monkeypatch.setattr(client_module.time, "sleep", lambda _s: None)
    yield


# ── retry_with_backoff ─────────────────────────────────────────────
class TestRetryWithBackoff:
    def test_retry_succeeds_on_2nd_attempt(self):
        calls = {"n": 0}

        @retry_with_backoff(max_attempts=4, base_delay=0.01)
        def flaky():
            calls["n"] += 1
            if calls["n"] < 2:
                raise TimeoutError("transient")
            return "ok"

        assert flaky() == "ok"
        assert calls["n"] == 2

    def test_retry_exhausts(self):
        calls = {"n": 0}

        @retry_with_backoff(max_attempts=4, base_delay=0.01)
        def always_fail():
            calls["n"] += 1
            raise ConnectionError("down")

        with pytest.raises(ConnectionError, match="down"):
            always_fail()
        assert calls["n"] == 4

    def test_retry_no_retry_on_value_error(self):
        calls = {"n": 0}

        @retry_with_backoff(max_attempts=4, base_delay=0.01)
        def bad_input():
            calls["n"] += 1
            raise ValueError("client error")

        with pytest.raises(ValueError, match="client error"):
            bad_input()
        # 业务错误只调一次, 不重试
        assert calls["n"] == 1

    def test_retry_handles_httpx_errors(self):
        calls = {"n": 0}

        @retry_with_backoff(max_attempts=3, base_delay=0.01)
        def flaky_httpx():
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ReadTimeout("read timeout")
            if calls["n"] == 2:
                raise httpx.ConnectError("connect refused")
            return {"text": "ok"}

        assert flaky_httpx() == {"text": "ok"}
        assert calls["n"] == 3

    def test_retryable_exceptions_includes_httpx(self):
        assert httpx.ConnectError in RETRYABLE_EXCEPTIONS
        assert httpx.ReadTimeout in RETRYABLE_EXCEPTIONS

    def test_retryable_exceptions_include_openai_sdk(self):
        """回归: openai SDK 异常 (429/5xx/超时) 必须进重试白名单.

        openai 的 APITimeoutError/APIConnectionError 不继承标准 TimeoutError/
        ConnectionError, 之前白名单只列标准 + httpx 类型, 与 SDK 零交集,
        退避层完全死掉, 429/5xx 直接切 provider failover.
        """
        from openai import APIConnectionError, APITimeoutError
        from openai._exceptions import InternalServerError, RateLimitError

        for exc in (
            APITimeoutError,
            APIConnectionError,
            InternalServerError,
            RateLimitError,
        ):
            assert exc in RETRYABLE_EXCEPTIONS, exc

    def test_retry_retries_openai_rate_limit_error(self, monkeypatch):
        """429 (RateLimitError) 走重试退避, 不再直接 failover."""
        from openai._exceptions import RateLimitError

        calls = {"n": 0}

        @retry_with_backoff(max_attempts=3, base_delay=0.01)
        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise RateLimitError("rate limited", response=MagicMock(), body=None)
            return {"text": "ok"}

        assert flaky() == {"text": "ok"}
        assert calls["n"] == 3


# ── CircuitBreaker ─────────────────────────────────────────────────
class TestCircuitBreaker:
    def test_circuit_opens_after_threshold(self):
        clock = {"t": 0.0}
        breaker = CircuitBreaker(
            failure_threshold=5, reset_timeout=60.0, clock=lambda: clock["t"]
        )
        fn = MagicMock(side_effect=ConnectionError("nope"))

        for i in range(5):
            with pytest.raises(ConnectionError):
                breaker.call(fn)
        assert breaker.state == "open"

        # 第 6 次必须被熔断器直接拒绝, 不再调用 fn
        with pytest.raises(CircuitOpenError):
            breaker.call(fn)
        assert fn.call_count == 5

    def test_circuit_half_open_recovery(self):
        clock = {"t": 0.0}
        breaker = CircuitBreaker(
            failure_threshold=2, reset_timeout=10.0, clock=lambda: clock["t"]
        )
        fail = MagicMock(side_effect=ConnectionError("nope"))
        ok = MagicMock(return_value="ok")

        for _ in range(2):
            with pytest.raises(ConnectionError):
                breaker.call(fail)
        assert breaker.state == "open"

        # 冷却未结束 — 仍拒绝
        clock["t"] = 5.0
        with pytest.raises(CircuitOpenError):
            breaker.call(ok)
        assert ok.call_count == 0

        # 冷却结束 — 放行一次, 成功 → closed
        clock["t"] = 11.0
        assert breaker.call(ok) == "ok"
        assert breaker.state == "closed"

        # closed 状态下可继续正常调用
        assert breaker.call(ok) == "ok"
        assert ok.call_count == 2

    def test_circuit_half_open_failure_reopens(self):
        clock = {"t": 0.0}
        breaker = CircuitBreaker(
            failure_threshold=2, reset_timeout=5.0, clock=lambda: clock["t"]
        )
        fail = MagicMock(side_effect=ConnectionError("nope"))

        for _ in range(2):
            with pytest.raises(ConnectionError):
                breaker.call(fail)
        assert breaker.state == "open"

        # 冷却结束 → half_open 放行; 仍失败 → 重新 open
        clock["t"] = 6.0
        with pytest.raises(ConnectionError):
            breaker.call(fail)
        assert breaker.state == "open"

        # 再次冷却期内拒绝
        with pytest.raises(CircuitOpenError):
            breaker.call(fail)

    def test_circuit_state_persisted(self):
        """多次调用时, 成功会重置 failure_count, 不会无端跳闸。"""
        clock = {"t": 0.0}
        breaker = CircuitBreaker(
            failure_threshold=3, reset_timeout=10.0, clock=lambda: clock["t"]
        )
        fail = MagicMock(side_effect=ConnectionError("nope"))
        ok = MagicMock(return_value="ok")

        # 1 次失败
        with pytest.raises(ConnectionError):
            breaker.call(fail)
        assert breaker.state == "closed"
        # 成功重置计数
        breaker.call(ok)
        # 再连败 2 次也不会跳 (3 次阈值, 计数被重置过)
        for _ in range(2):
            with pytest.raises(ConnectionError):
                breaker.call(fail)
        assert breaker.state == "closed"
        # 第 3 次失败才跳
        with pytest.raises(ConnectionError):
            breaker.call(fail)
        assert breaker.state == "open"

    def test_metrics_increment(self):
        clock = {"t": 0.0}
        breaker = CircuitBreaker(
            failure_threshold=2, reset_timeout=10.0, clock=lambda: clock["t"]
        )
        fail = MagicMock(side_effect=ConnectionError("nope"))
        ok = MagicMock(return_value="ok")

        # 2 次成功
        breaker.call(ok)
        breaker.call(ok)
        # 2 次失败 (触发 open)
        with pytest.raises(ConnectionError):
            breaker.call(fail)
        with pytest.raises(ConnectionError):
            breaker.call(fail)
        # 1 次被拒
        with pytest.raises(CircuitOpenError):
            breaker.call(ok)

        assert breaker.metrics == {"success": 2, "failure": 2, "rejected": 1}

    def test_circuit_open_error_is_runtime_error(self):
        """CircuitOpenError 应是 RuntimeError 子类, 方便上层统一兜底。"""
        assert issubclass(CircuitOpenError, RuntimeError)

    def test_invalid_construction(self):
        with pytest.raises(ValueError):
            CircuitBreaker(failure_threshold=0)
        with pytest.raises(ValueError):
            CircuitBreaker(reset_timeout=0)


# ── LLMClient 集成 (轻量集成测试) ──────────────────────────────────
class TestLLMClientResilience:
    def test_client_has_circuit_breaker(self, monkeypatch):
        monkeypatch.setenv("ATA_LLM_CIRCUIT_THRESHOLD", "7")
        monkeypatch.setenv("ATA_LLM_CIRCUIT_RESET", "30")
        client = LLMClient(provider="qwen")
        assert isinstance(client._circuit_breaker, CircuitBreaker)
        assert client._circuit_breaker._failure_threshold == 7
        assert client._circuit_breaker._reset_timeout == 30.0

    def test_chat_uses_circuit_breaker(self, monkeypatch):
        """chat 失败时, circuit_breaker 计数 +1。"""
        monkeypatch.setenv("ATA_LLM_CIRCUIT_THRESHOLD", "5")
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai")
        # 用 monkey patch 把 _dispatch 替换为总是抛连接错误
        monkeypatch.setattr(
            client,
            "_dispatch",
            MagicMock(side_effect=ConnectionError("down")),
        )
        # 重试 4 次后抛出 — 每一次都会经过熔断器
        # (_allow_failover=False: 只测 retry/熔断, 不触发 provider failover)
        with pytest.raises(ConnectionError):
            client.chat([{"role": "user", "content": "hi"}], _allow_failover=False)
        # 4 次失败全部被熔断器计数
        assert client._circuit_breaker.metrics["failure"] == 4
        assert client._circuit_breaker.metrics["success"] == 0

    def test_chat_success_resets_breaker(self, monkeypatch):
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai")
        # 注入 4 次失败 (retry 满 4 次); 注意 ConnectionError 是可重试异常
        monkeypatch.setattr(
            client,
            "_dispatch",
            MagicMock(side_effect=ConnectionError("down")),
        )
        with pytest.raises(ConnectionError):
            client.chat([{"role": "user", "content": "x"}], _allow_failover=False)
        # 4 次重试全部进入熔断器 → 计数 == 4
        assert client._circuit_breaker._failure_count == 4

        # 换成成功 → 计数清零, 状态回 closed
        monkeypatch.setattr(
            client,
            "_dispatch",
            MagicMock(return_value="hello"),
        )
        assert client.chat([{"role": "user", "content": "x"}]) == "hello"
        assert client._circuit_breaker._failure_count == 0
        assert client._circuit_breaker.state == "closed"

    def test_chat_value_error_not_retried(self, monkeypatch):
        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        client = LLMClient(provider="openai")
        dispatch = MagicMock(side_effect=ValueError("client error"))
        monkeypatch.setattr(client, "_dispatch", dispatch)
        with pytest.raises(ValueError, match="client error"):
            client.chat([{"role": "user", "content": "x"}])
        # 业务错误只走 1 次, 不重试
        assert dispatch.call_count == 1
        # 业务错误仍被熔断器记为失败 (任何异常都计数)
        assert client._circuit_breaker.metrics["failure"] == 1


class TestSharedCircuitBreaker:
    def test_breaker_is_shared_per_provider(self, monkeypatch):
        monkeypatch.setenv("ATA_LLM_CIRCUIT_THRESHOLD", "2")
        c1 = LLMClient(provider="qwen")
        c2 = LLMClient(provider="qwen")
        assert c1._circuit_breaker is c2._circuit_breaker  # 进程级单例

    def test_failures_accumulate_across_instances(self, monkeypatch):
        """同一 provider 的多个 LLMClient 共享熔断 state — 跨请求累积."""
        monkeypatch.setenv("ATA_LLM_CIRCUIT_THRESHOLD", "2")
        monkeypatch.setenv("ATA_LLM_CIRCUIT_RESET", "60")
        c1 = LLMClient(provider="qwen")
        c2 = LLMClient(provider="qwen")

        def boom(*_a, **_k):
            raise ConnectionError("down")

        with pytest.raises(ConnectionError):
            c1._circuit_breaker.call(boom)
        with pytest.raises(ConnectionError):
            c2._circuit_breaker.call(boom)
        # 第 3 次被熔断拒绝 — 证明跨实例 (跨请求) 累积到阈值
        with pytest.raises(CircuitOpenError):
            c1._circuit_breaker.call(boom)


class TestCrossProviderFailover:
    def test_chat_fails_over_to_backup_provider(self, monkeypatch):
        from advanced_trading_agent.llm.client import (
            LLMClient,
            _reset_breakers,
            set_thread_api_key,
        )

        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        set_thread_api_key("DASHSCOPE_API_KEY", "test-qwen-key")
        set_thread_api_key("DEEPSEEK_API_KEY", "test-deepseek-key")
        _reset_breakers()

        def fake_dispatch(self, kwargs, response_format=None):
            if self.provider == "qwen":
                raise ConnectionError("qwen down")
            return "deepseek-ok"

        monkeypatch.setattr(LLMClient, "_dispatch", fake_dispatch)
        client = LLMClient(provider="qwen")
        result = client.chat([{"role": "user", "content": "hi"}])
        assert result == "deepseek-ok"

    def test_no_failover_when_backup_breaker_open(self, monkeypatch):
        from advanced_trading_agent.llm.client import (
            LLMClient,
            _get_circuit_breaker,
            _reset_breakers,
            set_thread_api_key,
        )

        monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
        set_thread_api_key("DASHSCOPE_API_KEY", "test-qwen-key")
        set_thread_api_key("DEEPSEEK_API_KEY", "test-deepseek-key")
        _reset_breakers()
        # 把 deepseek 熔断打到 open → 不应 failover
        brk = _get_circuit_breaker("deepseek")
        brk._failure_count = brk._failure_threshold
        brk._state = "open"
        brk._last_failure_at = None

        def fake_dispatch(self, kwargs, response_format=None):
            raise ConnectionError("all down")

        monkeypatch.setattr(LLMClient, "_dispatch", fake_dispatch)
        client = LLMClient(provider="qwen")
        with pytest.raises(ConnectionError):
            client.chat([{"role": "user", "content": "hi"}])


def test_chat_value_error_does_not_trigger_provider_failover(monkeypatch):
    """回归: 客户端 ValueError 是代码问题, 不触发 provider failover.

    之前 failover 对任意异常触发; 加了真实可用的 minimax 供应商后, 测试 mock
    的 ValueError 会真的 failover 到 minimax 并成功, 掩盖业务错误.
    """

    monkeypatch.delenv("ATA_DISABLE_LLM", raising=False)
    client = LLMClient(provider="openai")
    monkeypatch.setattr(
        client, "_dispatch", MagicMock(side_effect=ValueError("client bug"))
    )
    monkeypatch.setattr(
        client,
        "_call_with_failover",
        MagicMock(side_effect=AssertionError("ValueError 不应触发 failover")),
    )
    with pytest.raises(ValueError):
        client.chat([{"role": "user", "content": "x"}])


def test_thread_llm_override_selects_provider_and_model():
    """回归: 前端选的 provider/model 通过 thread override 生效 (多供应商按需切换)."""
    from advanced_trading_agent.llm.client import (
        clear_thread_llm_overrides,
        set_thread_llm_overrides,
    )

    try:
        set_thread_llm_overrides(provider="deepseek", model="deepseek-chat")
        client = LLMClient()
        assert client.provider == "deepseek"
        assert client.model == "deepseek-chat"
    finally:
        clear_thread_llm_overrides()

    # 清除后回落 config 默认
    fallback = LLMClient()
    assert fallback.provider != "deepseek"
