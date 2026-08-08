"""LLM Response Cache 测试 — 缓存命中 / 跳过条件 / TTL / LRU / 持久化."""

from __future__ import annotations

import json
import time

from advanced_trading_agent.llm.response_cache import (
    LLMResponseCache,
    _cache_key,
    _normalize_messages,
)


# ── 基础: hit / miss ───────────────────────────────────────────────


def test_cache_miss_then_hit():
    cache = LLMResponseCache(enabled=True)
    msgs = [{"role": "user", "content": "hello"}]
    assert cache.get(provider="qwen", model="m", temperature=0.1, messages=msgs) is None
    cache.store(
        provider="qwen", model="m", temperature=0.1, messages=msgs, response="hi"
    )
    assert cache.get(provider="qwen", model="m", temperature=0.1, messages=msgs) == "hi"


def test_cache_key_changes_with_temperature():
    msgs = [{"role": "user", "content": "x"}]
    k1 = _cache_key(provider="qwen", model="m", temperature=0.1, messages=msgs)
    k2 = _cache_key(provider="qwen", model="m", temperature=0.2, messages=msgs)
    assert k1 != k2


def test_cache_key_stable_for_langchain_messages():
    """LangChain HumanMessage 和 dict 应生成相同的 key."""
    from langchain_core.messages import HumanMessage, SystemMessage

    dict_msgs = [
        {"role": "system", "content": "you are"},
        {"role": "user", "content": "hi"},
    ]
    lc_msgs = [SystemMessage(content="you are"), HumanMessage(content="hi")]
    k1 = _cache_key(provider="qwen", model="m", temperature=0.1, messages=dict_msgs)
    k2 = _cache_key(provider="qwen", model="m", temperature=0.1, messages=lc_msgs)
    assert k1 == k2


def test_cache_key_ignores_tool_calls_field():
    """tool_calls 字段不参与 key — 它是动态的, 不该区分缓存。"""
    msgs_with = [
        {"role": "user", "content": "x", "tool_calls": [{"id": "t1"}]},
    ]
    msgs_without = [{"role": "user", "content": "x"}]
    k1 = _cache_key(provider="qwen", model="m", temperature=0.1, messages=msgs_with)
    k2 = _cache_key(provider="qwen", model="m", temperature=0.1, messages=msgs_without)
    assert k1 == k2


def test_normalize_messages_handles_langchain_human():
    from langchain_core.messages import HumanMessage, AIMessage

    msgs = [HumanMessage(content="q1"), AIMessage(content="a1")]
    out = _normalize_messages(msgs)
    assert out == [
        {"role": "user", "content": "q1"},
        {"role": "assistant", "content": "a1"},
    ]


# ── should_skip 条件 ───────────────────────────────────────────────


def test_should_skip_disabled():
    cache = LLMResponseCache(enabled=False)
    assert (
        cache.should_skip(
            temperature=0.1,
            has_response_format=False,
            has_tool_calls=False,
            use_cache=True,
        )
        == "cache_disabled"
    )


def test_should_skip_use_cache_false():
    cache = LLMResponseCache(enabled=True)
    assert (
        cache.should_skip(
            temperature=0.1,
            has_response_format=False,
            has_tool_calls=False,
            use_cache=False,
        )
        == "use_cache_false"
    )


def test_should_skip_tool_calls():
    cache = LLMResponseCache(enabled=True)
    assert (
        cache.should_skip(
            temperature=0.1,
            has_response_format=False,
            has_tool_calls=True,
            use_cache=True,
        )
        == "tool_calls_present"
    )


def test_should_skip_structured_output():
    cache = LLMResponseCache(enabled=True)
    assert (
        cache.should_skip(
            temperature=0.1,
            has_response_format=True,
            has_tool_calls=False,
            use_cache=True,
        )
        == "response_format_structured"
    )


def test_should_skip_high_temperature():
    cache = LLMResponseCache(enabled=True)
    assert (
        cache.should_skip(
            temperature=0.7,
            has_response_format=False,
            has_tool_calls=False,
            use_cache=True,
        )
        == "high_temperature"
    )


def test_should_skip_passes_normal_case():
    cache = LLMResponseCache(enabled=True)
    assert (
        cache.should_skip(
            temperature=0.1,
            has_response_format=False,
            has_tool_calls=False,
            use_cache=True,
        )
        is None
    )


def test_skips_count_in_metrics():
    cache = LLMResponseCache(enabled=True)
    cache.should_skip(
        temperature=0.7, has_response_format=False, has_tool_calls=False, use_cache=True
    )
    cache.should_skip(
        temperature=0.1, has_response_format=True, has_tool_calls=False, use_cache=True
    )
    cache.should_skip(
        temperature=0.1, has_response_format=False, has_tool_calls=True, use_cache=True
    )
    stats = cache.stats()
    assert stats["skips"] == 3
    assert stats["bypass"] == 0


# ── TTL ────────────────────────────────────────────────────────────


def test_ttl_expiry():
    fake_now = [1000.0]

    def clock():
        return fake_now[0]

    cache = LLMResponseCache(ttl_s=60, enabled=True, clock=clock)
    msgs = [{"role": "user", "content": "x"}]
    cache.store(
        provider="qwen", model="m", temperature=0.1, messages=msgs, response="hi"
    )

    fake_now[0] = 1050.0  # within TTL
    assert cache.get(provider="qwen", model="m", temperature=0.1, messages=msgs) == "hi"

    fake_now[0] = 1061.0  # past TTL
    assert cache.get(provider="qwen", model="m", temperature=0.1, messages=msgs) is None


def test_hit_count_increments_on_repeated_hits():
    cache = LLMResponseCache(enabled=True)
    msgs = [{"role": "user", "content": "x"}]
    cache.store(
        provider="qwen", model="m", temperature=0.1, messages=msgs, response="hi"
    )
    for _ in range(3):
        cache.get(provider="qwen", model="m", temperature=0.1, messages=msgs)
    stats = cache.stats()
    assert stats["hits"] == 3


# ── LRU 淘汰 ───────────────────────────────────────────────────────


def test_lru_eviction():
    cache = LLMResponseCache(max_entries=3, enabled=True)
    for i in range(4):
        cache.store(
            provider="qwen",
            model="m",
            temperature=0.1,
            messages=[{"role": "user", "content": f"q{i}"}],
            response=f"a{i}",
        )
    stats = cache.stats()
    assert stats["size"] == 3
    assert stats["evictions"] == 1
    # 第 0 条被淘汰
    assert (
        cache.get(
            provider="qwen",
            model="m",
            temperature=0.1,
            messages=[{"role": "user", "content": "q0"}],
        )
        is None
    )


def test_lru_touch_on_hit():
    """hit 时 move_to_end, 不会被先淘汰."""
    cache = LLMResponseCache(max_entries=3, enabled=True)
    cache.store(
        provider="qwen",
        model="m",
        temperature=0.1,
        messages=[{"role": "user", "content": "q0"}],
        response="a0",
    )
    cache.store(
        provider="qwen",
        model="m",
        temperature=0.1,
        messages=[{"role": "user", "content": "q1"}],
        response="a1",
    )
    cache.store(
        provider="qwen",
        model="m",
        temperature=0.1,
        messages=[{"role": "user", "content": "q2"}],
        response="a2",
    )
    # 访问 q0, 让它变成最近使用
    cache.get(
        provider="qwen",
        model="m",
        temperature=0.1,
        messages=[{"role": "user", "content": "q0"}],
    )
    # 再写一条, q1 应该是被淘汰的那个 (q0 刚被 touch)
    cache.store(
        provider="qwen",
        model="m",
        temperature=0.1,
        messages=[{"role": "user", "content": "q3"}],
        response="a3",
    )
    assert (
        cache.get(
            provider="qwen",
            model="m",
            temperature=0.1,
            messages=[{"role": "user", "content": "q0"}],
        )
        == "a0"
    )
    assert (
        cache.get(
            provider="qwen",
            model="m",
            temperature=0.1,
            messages=[{"role": "user", "content": "q1"}],
        )
        is None
    )


# ── 持久化 ─────────────────────────────────────────────────────────


def test_persistence_load_and_recover(tmp_path):
    persist = tmp_path / "cache.jsonl"
    c1 = LLMResponseCache(enabled=True, persist_path=str(persist))
    msgs = [{"role": "user", "content": "persist"}]
    c1.store(
        provider="qwen", model="m", temperature=0.1, messages=msgs, response="persisted"
    )

    c2 = LLMResponseCache(enabled=True, persist_path=str(persist))
    assert (
        c2.get(provider="qwen", model="m", temperature=0.1, messages=msgs)
        == "persisted"
    )


def test_persistence_skips_malformed_lines(tmp_path):
    persist = tmp_path / "cache.jsonl"
    with open(persist, "w", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {"key": "k1", "response": "ok", "created_at": time.time(), "ttl_s": 60}
            )
            + "\n"
        )
        f.write("not-json-line\n")
        f.write(
            json.dumps(
                {"response": "missing-key", "created_at": time.time(), "ttl_s": 60}
            )
            + "\n"
        )

    c = LLMResponseCache(enabled=True, persist_path=str(persist))
    stats = c.stats()
    # 只有第一条合法
    assert stats["size"] == 1


def test_empty_response_not_stored():
    cache = LLMResponseCache(enabled=True)
    cache.store(
        provider="qwen",
        model="m",
        temperature=0.1,
        messages=[{"role": "user", "content": "x"}],
        response="",
    )
    assert cache.stats()["size"] == 0
    assert cache.stats()["stores"] == 0


def test_clear():
    cache = LLMResponseCache(enabled=True)
    cache.store(
        provider="qwen",
        model="m",
        temperature=0.1,
        messages=[{"role": "user", "content": "x"}],
        response="hi",
    )
    assert cache.stats()["size"] == 1
    cache.clear()
    assert cache.stats()["size"] == 0


# ── 单例 ───────────────────────────────────────────────────────────


def test_singleton_returns_same_instance():
    LLMResponseCache.set_default(None)
    a = LLMResponseCache.get_default()
    b = LLMResponseCache.get_default()
    assert a is b


def test_set_default_resets():
    LLMResponseCache.set_default(None)
    a = LLMResponseCache.get_default()
    LLMResponseCache.set_default(None)
    b = LLMResponseCache.get_default()
    assert a is not b


# ── 环境变量开关 ───────────────────────────────────────────────────


def test_env_disables_cache(monkeypatch):
    monkeypatch.setenv("ATA_LLM_CACHE_ENABLED", "0")
    cache = LLMResponseCache()
    assert cache.stats()["enabled"] is False


def test_env_ttl_and_max(monkeypatch):
    monkeypatch.setenv("ATA_LLM_CACHE_TTL_SECONDS", "120")
    monkeypatch.setenv("ATA_LLM_CACHE_MAX_ENTRIES", "32")
    cache = LLMResponseCache()
    assert cache._ttl_s == 120
    assert cache._max_entries == 32
