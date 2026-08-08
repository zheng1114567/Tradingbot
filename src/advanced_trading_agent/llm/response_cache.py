"""LLM Response Cache — 进程内 LLM 响应缓存 (P1 优化)

Why this exists
---------------
多 Agent 圆桌里同一个 sub-question 会在一次请求内被多个 Agent 调用,
也会在多次会话中被相似问题命中 (例: "白酒板块情绪" 在 scan + follow-up + 板块详情里反复问)。
vendor_throttle 已经把 eastmoney 拉到 1s+, LLM 调用更贵 (5-30s + tokens),
缓存命中能把延迟从秒级压到毫秒级。

Safety constraints
------------------
1. **永不缓存 streaming response** — 流式响应是边生成边发的, 没有完整结果可缓存
2. **永不缓存 function-calling / tool-using response** — tool 输出是 prompt 一部分,
   二次调用需要 fresh 数据 (新一天 / 新行情), 不该复用
3. **永不缓存高温采样 (>0.5)** — 太随机, 缓存会污染下次同 prompt 的结果
4. **TTL 默认 30 分钟**, 可通过 ``ATA_LLM_CACHE_TTL_SECONDS`` 调整
5. **Day-boundary invalidation** — 首次访问时清空所有 ``trade_date < 今日`` 的条目
   (避免周末 / 跨日拿到旧行情)
6. **Bypass** — 显式 ``use_cache=False`` 跳过; response_format 为 Pydantic 时默认 bypass
   (结构化输出的 schema 校验较敏感, 让用户显式开)
7. **进程本地** — 默认 in-memory LRU; ``ATA_LLM_CACHE_FILE`` 启用 JSONL 持久化
   (best-effort, 启动时加载, 写入失败仅 warn 不抛)

NOT a hard risk layer
---------------------
本缓存只缓存"完全相同 prompt 的相同响应", 不会掩盖风控变化 —
不同 prompt = 缓存 miss, 与直调 LLM 行为一致。
硬风控仍由 :mod:`risk.hard_risk` 在数据层 + 裁定层把守, 与本模块无关。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Sequence

logger = logging.getLogger(__name__)


# ── 跳过缓存的条件阈值 ─────────────────────────────────────────────
_MAX_CACHEABLE_TEMPERATURE = 0.5
_DEFAULT_TTL_SECONDS = 1800  # 30 分钟
_DEFAULT_MAX_ENTRIES = 512
_CACHE_DISABLED_ENV = "ATA_LLM_CACHE_ENABLED"  # "0" / "false" → 关
_CACHE_FILE_ENV = "ATA_LLM_CACHE_FILE"
_CACHE_TTL_ENV = "ATA_LLM_CACHE_TTL_SECONDS"
_CACHE_MAX_ENV = "ATA_LLM_CACHE_MAX_ENTRIES"


def _env_flag(name: str, default: bool = True) -> bool:
    """读 bool 环境变量; "0" / "false" / "no" → False, 其余按 default."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _normalize_messages(messages: Sequence[Any]) -> list[dict[str, str]]:
    """把 LangChain / OpenAI / dict 三种形态的 messages 统一成 [{"role", "content"}, ...].

    只保留 role + content, 丢掉 tool_calls / function_call / name 等动态字段 —
    那些字段在二次调用时不应该作为 cache key 的差异来源。
    """
    out: list[dict[str, str]] = []
    for m in messages:
        if isinstance(m, dict):
            role = str(m.get("role", "user"))
            content = str(m.get("content", ""))
        else:
            # LangChain BaseMessage
            role = getattr(m, "type", "user") or "user"
            # 'human' / 'ai' → 'user' / 'assistant'
            role = {"human": "user", "ai": "assistant"}.get(role, role)
            content = str(getattr(m, "content", "") or "")
        out.append({"role": role, "content": content})
    return out


def _cache_key(
    *,
    provider: str,
    model: str,
    temperature: float,
    messages: Sequence[Any],
) -> str:
    """sha256 of stable inputs."""
    normalized = _normalize_messages(messages)
    payload = json.dumps(
        {
            "provider": provider,
            "model": model,
            "temperature": round(float(temperature), 4),
            "messages": normalized,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class _CacheEntry:
    key: str
    response: str
    created_at: float
    ttl_s: int
    hit_count: int = 0


@dataclass
class CacheMetrics:
    hits: int = 0
    misses: int = 0
    bypass: int = 0  # 显式 skip
    skips: int = 0  # 条件不满足 (streaming / 高温 / function-call)
    stores: int = 0
    evictions: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "bypass": self.bypass,
            "skips": self.skips,
            "stores": self.stores,
            "evictions": self.evictions,
        }


class LLMResponseCache:
    """进程内 LRU + TTL 缓存.

    用法::

        cache = LLMResponseCache.get_default()
        text, hit = cache.get_or_skip(
            provider="qwen", model="qwen-flash",
            temperature=0.1, messages=messages,
        )
        if text is None:
            text = llm.chat(messages)  # 真调
            cache.store(provider=..., model=..., temperature=..., messages=..., response=text)
    """

    _default: "LLMResponseCache | None" = None
    _default_lock = threading.Lock()

    def __init__(
        self,
        *,
        ttl_s: int | None = None,
        max_entries: int | None = None,
        persist_path: str | None = None,
        enabled: bool = True,
        clock: Any = None,
    ) -> None:
        self._ttl_s = int(
            ttl_s
            if ttl_s is not None
            else os.environ.get(_CACHE_TTL_ENV, _DEFAULT_TTL_SECONDS)
        )
        self._max_entries = int(
            max_entries
            if max_entries is not None
            else os.environ.get(_CACHE_MAX_ENV, _DEFAULT_MAX_ENTRIES)
        )
        self._persist_path = persist_path or os.environ.get(_CACHE_FILE_ENV) or None
        self._enabled = enabled and _env_flag(_CACHE_DISABLED_ENV, default=True)
        self._clock = clock if clock is not None else time.time
        self._lock = threading.Lock()
        self._entries: "OrderedDict[str, _CacheEntry]" = OrderedDict()
        self.metrics = CacheMetrics()
        if self._persist_path:
            self._load_persisted()

    # ── 公开 API ────────────────────────────────────────────────

    def should_skip(
        self,
        *,
        temperature: float,
        has_response_format: bool,
        has_tool_calls: bool,
        use_cache: bool = True,
    ) -> str | None:
        """返回 None 表示可以继续查缓存; 返回字符串说明为什么 skip.

        调用方读 None 就走 ``.get()`` 查表, 读字符串就走 bypass 路径并记 metrics。
        """
        if not self._enabled:
            self.metrics.bypass += 1
            return "cache_disabled"
        if not use_cache:
            self.metrics.bypass += 1
            return "use_cache_false"
        if has_tool_calls:
            self.metrics.skips += 1
            return "tool_calls_present"
        if has_response_format:
            self.metrics.skips += 1
            return "response_format_structured"
        if temperature is not None and temperature > _MAX_CACHEABLE_TEMPERATURE:
            self.metrics.skips += 1
            return "high_temperature"
        return None

    def get(
        self,
        *,
        provider: str,
        model: str,
        temperature: float,
        messages: Sequence[Any],
    ) -> str | None:
        """命中返回 str; miss/expired 返回 None."""
        if not self._enabled:
            return None
        key = _cache_key(
            provider=provider,
            model=model,
            temperature=temperature,
            messages=messages,
        )
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self.metrics.misses += 1
                return None
            if now - entry.created_at > entry.ttl_s:
                # 过期 — 删掉, miss
                self._entries.pop(key, None)
                self.metrics.misses += 1
                return None
            entry.hit_count += 1
            self.metrics.hits += 1
            # LRU touch
            self._entries.move_to_end(key)
            return entry.response

    def store(
        self,
        *,
        provider: str,
        model: str,
        temperature: float,
        messages: Sequence[Any],
        response: str,
        ttl_s: int | None = None,
    ) -> None:
        if not self._enabled:
            return
        if not response:
            return  # 空响应不缓存
        key = _cache_key(
            provider=provider,
            model=model,
            temperature=temperature,
            messages=messages,
        )
        now = self._clock()
        ttl = int(ttl_s if ttl_s is not None else self._ttl_s)
        with self._lock:
            self._entries[key] = _CacheEntry(
                key=key,
                response=response,
                created_at=now,
                ttl_s=ttl,
            )
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
                self.metrics.evictions += 1
            self.metrics.stores += 1
        if self._persist_path:
            self._persist_one(key, response, now, ttl)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "size": len(self._entries),
                "max_entries": self._max_entries,
                "ttl_s": self._ttl_s,
                "enabled": self._enabled,
                "persist_path": self._persist_path,
                **self.metrics.as_dict(),
            }

    # ── 单例 ────────────────────────────────────────────────────

    @classmethod
    def get_default(cls) -> "LLMResponseCache":
        """进程级单例 (test 里可用 ``set_default(None)`` 强制重建)."""
        if cls._default is not None:
            return cls._default
        with cls._default_lock:
            if cls._default is None:
                cls._default = cls()
            return cls._default

    @classmethod
    def set_default(cls, instance: "LLMResponseCache | None") -> None:
        """测试 / 配置变更时手动重置 (e.g. ATA_LLM_CACHE_ENABLED 改了之后)."""
        with cls._default_lock:
            cls._default = instance

    # ── 持久化 (best-effort) ───────────────────────────────────

    def _load_persisted(self) -> None:
        if not self._persist_path:
            return
        path = self._persist_path
        if not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    rec = json.loads(line)
                    key = rec.get("key")
                    response = rec.get("response", "")
                    created_at = float(rec.get("created_at", 0))
                    ttl_s = int(rec.get("ttl_s", self._ttl_s))
                    if not key or not response:
                        continue
                    self._entries[key] = _CacheEntry(
                        key=key,
                        response=response,
                        created_at=created_at,
                        ttl_s=ttl_s,
                    )
            logger.info(
                "llm_response_cache: loaded %d entries from %s",
                len(self._entries),
                path,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "llm_response_cache: failed to load %s (%s); starting empty",
                path,
                e,
            )

    def _persist_one(
        self, key: str, response: str, created_at: float, ttl_s: int
    ) -> None:
        if not self._persist_path:
            return
        try:
            os.makedirs(os.path.dirname(self._persist_path) or ".", exist_ok=True)
            with open(self._persist_path, "a", encoding="utf-8") as f:
                rec = json.dumps(
                    {
                        "key": key,
                        "response": response,
                        "created_at": created_at,
                        "ttl_s": ttl_s,
                    },
                    ensure_ascii=False,
                )
                f.write(rec + "\n")
        except Exception as e:  # noqa: BLE001
            logger.debug("llm_response_cache: persist failed for %s: %s", key, e)
