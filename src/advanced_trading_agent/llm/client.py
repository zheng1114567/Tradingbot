"""
LLM 客户端 — 多供应商支持 (Qwen, DeepSeek, OpenAI, Anthropic)

借鉴 TradingAgents 的 llm_clients/*.py 模式,
但简化了配置, 默认使用 Qwen。

弹性层 (v0.3.0):
- ``retry_with_backoff`` 装饰器: 指数退避 + 抖动, 仅对可恢复错误生效
- ``CircuitBreaker``: closed / open / half-open 三态熔断, 防止雪崩
- ``CircuitOpenError``: 熔断打开时显式抛出的异常
"""

from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from collections.abc import Generator, Iterator, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from typing import Any

import httpx
from openai import APIConnectionError, APITimeoutError, BadRequestError
from openai import OpenAI
from openai._exceptions import InternalServerError, RateLimitError

from ..config import config
from .provider_registry import first_env_value, provider_spec, resolve_base_url

logger = logging.getLogger(__name__)


# ── 弹性: 重试 + 熔断 ──────────────────────────────────────────────
# 仅对底层网络 / 握手类错误重试; 业务错误 (4xx) 不应重试。
# 注意: openai SDK 的 APITimeoutError/APIConnectionError 不继承标准
# TimeoutError/ConnectionError, 429/5xx 也走独立的 _exceptions 类型 —
# 之前白名单只列标准/httpx 类型, 与 SDK 异常零交集, 退避层是死代码。
RETRYABLE_EXCEPTIONS: tuple[type[BaseException], ...] = (
    TimeoutError,
    ConnectionError,
    httpx.ConnectError,
    httpx.ReadTimeout,
    APITimeoutError,
    APIConnectionError,
    InternalServerError,
    RateLimitError,
)


class CircuitOpenError(RuntimeError):
    """Raised when the LLM circuit breaker is open and refuses the call."""


def retry_with_backoff(
    max_attempts: int = 4,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    *,
    sleep: Any = None,
):
    """指数退避重试装饰器, 1s → 2s → 4s → 8s, ±25% jitter, 只重试可恢复错误。

    仅捕获 :data:`RETRYABLE_EXCEPTIONS`; 业务错误 (如 ``ValueError``) 直接抛出。
    末次失败时抛出原异常, 不再 sleep。

    Args:
        max_attempts: 总尝试次数 (含首次)。
        base_delay: 基础退避秒数, 实际延迟 = ``base_delay * 2**attempt`` 后再 ±25%。
        max_delay: 延迟上限。
        sleep: 可选 sleep 函数 (测试用); 默认 :func:`time.sleep`。
    """

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            last_exc: BaseException | None = None
            sleeper = sleep if sleep is not None else time.sleep
            for attempt in range(max_attempts):
                try:
                    return fn(*args, **kwargs)
                except RETRYABLE_EXCEPTIONS as exc:
                    last_exc = exc
                    if attempt == max_attempts - 1:
                        break
                    delay = min(base_delay * (2**attempt), max_delay)
                    delay *= random.uniform(0.75, 1.25)
                    logger.warning(
                        "retry_with_backoff attempt=%s/%s delay=%.2fs err=%s",
                        attempt + 1,
                        max_attempts,
                        delay,
                        exc,
                    )
                    sleeper(delay)
            assert last_exc is not None  # for type-checkers
            raise last_exc

        return wrapper

    return decorator


class CircuitBreaker:
    """三态熔断器: closed → open → half-open → closed。

    - ``closed``: 正常调用, 失败计数累加。
    - ``open``: 连续 ``failure_threshold`` 次失败后, 拒绝所有调用 ``reset_timeout`` 秒。
    - ``half-open``: 冷却结束后放行一次; 成功 → ``closed``; 失败 → 重新 ``open``。

    ``metrics`` 字典暴露成功 / 失败 / 被拒次数, 供监控与测试。
    """

    def __init__(
        self,
        failure_threshold: int = 5,
        reset_timeout: float = 60.0,
        *,
        clock: Any = None,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if reset_timeout <= 0:
            raise ValueError("reset_timeout must be > 0")
        self._failure_count = 0
        self._failure_threshold = failure_threshold
        self._reset_timeout = reset_timeout
        self._state = "closed"  # closed / open / half_open
        self._last_failure_at: float | None = None
        self._lock = threading.Lock()
        self._clock = clock if clock is not None else time.time
        self.metrics: dict[str, int] = {"success": 0, "failure": 0, "rejected": 0}

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def call(self, fn, *args, **kwargs):
        with self._lock:
            if self._state == "open":
                elapsed = (
                    self._clock() - self._last_failure_at
                    if self._last_failure_at is not None
                    else float("inf")
                )
                if elapsed > self._reset_timeout:
                    self._state = "half_open"
                    logger.info("circuit breaker → half_open")
                else:
                    self.metrics["rejected"] += 1
                    raise CircuitOpenError("LLM circuit open, refusing call")
        try:
            result = fn(*args, **kwargs)
        except BaseException:  # noqa: BLE001 — 熔断需要捕获所有异常以计失败
            with self._lock:
                self.metrics["failure"] += 1
                self._failure_count += 1
                if (
                    self._state == "half_open"
                    or self._failure_count >= self._failure_threshold
                ):
                    self._state = "open"
                    self._last_failure_at = self._clock()
                    logger.error(
                        "circuit breaker → open (failures=%s)", self._failure_count
                    )
            raise
        with self._lock:
            self.metrics["success"] += 1
            self._failure_count = 0
            self._state = "closed"
        return result


class MissingAPIKeyError(RuntimeError):
    """Raised when an LLM call requires an API key but none is configured."""


# ── 进程级熔断器注册表 ─────────────────────────────────────────────
# 之前 CircuitBreaker 是 LLMClient 实例属性, 每请求新建 (TradingSystem →
# LLMClient → CircuitBreaker), 失败计数不跨请求累积 → 持续故障下熔断形同虚设.
# 现在按 provider 分桶, 同 provider 的所有实例共享 state (ADR-0004 语义).
_BREAKER_REGISTRY: dict[str, CircuitBreaker] = {}
_BREAKER_REGISTRY_LOCK = threading.Lock()


def _get_circuit_breaker(provider: str) -> CircuitBreaker:
    with _BREAKER_REGISTRY_LOCK:
        breaker = _BREAKER_REGISTRY.get(provider)
        if breaker is None:
            try:
                threshold = int(os.environ.get("ATA_LLM_CIRCUIT_THRESHOLD", "5"))
            except ValueError:
                threshold = 5
            try:
                reset = float(os.environ.get("ATA_LLM_CIRCUIT_RESET", "60"))
            except ValueError:
                reset = 60.0
            breaker = CircuitBreaker(
                failure_threshold=threshold,
                reset_timeout=reset,
            )
            _BREAKER_REGISTRY[provider] = breaker
        return breaker


def _reset_breakers() -> None:
    """Clear all breakers. Used by tests to avoid cross-test state leakage."""
    with _BREAKER_REGISTRY_LOCK:
        _BREAKER_REGISTRY.clear()


# ── Per-request / per-thread API key isolation ────────────────────────
# Web 端 per-request API key 走 thread-local 隔离, 绝不写入 os.environ,
# 避免污染其他工作线程和后续请求。 contextvars 同时提供, 让 async 协程
# 之间互不影响。 os.environ 仅作 fallback, 进程启动时的 base 配置。
_thread_api_key_storage = threading.local()
_async_api_key_storage: ContextVar[dict[str, str] | None] = ContextVar(
    "ata_async_api_key_storage", default=None
)


def _thread_key_map() -> dict[str, str]:
    """Return (or lazily create) the thread-local key map for this thread."""
    store = getattr(_thread_api_key_storage, "keys", None)
    if store is None:
        store = {}
        _thread_api_key_storage.keys = store
    return store


def _async_key_map() -> dict[str, str]:
    """Return (or lazily create) the contextvar key map for the current async task."""
    store = _async_api_key_storage.get()
    if store is None:
        store = {}
        _async_api_key_storage.set(store)
    return store


def set_thread_api_key(env_var_name: str, api_key: str | None) -> None:
    """Store an API key for the current thread/context, indexed by env-var name.

    The value is **never** written to ``os.environ`` — the web console uses this
    to attach a per-request key without leaking it to other worker threads.
    Both ``threading.local()`` and a ``ContextVar`` are populated so the key is
    visible from sync code in the worker thread and from async tasks it spawns.
    """
    name = str(env_var_name or "").strip()
    if not name:
        return
    if api_key is None or api_key == "":
        clear_thread_api_key(name)
        return
    _thread_key_map()[name] = str(api_key)
    _async_key_map()[name] = str(api_key)


def clear_thread_api_key(env_var_name: str | None = None) -> None:
    """Drop a single key (or all per-thread keys when *env_var_name* is None)."""
    if env_var_name is None:
        store = getattr(_thread_api_key_storage, "keys", None)
        if store is not None:
            store.clear()
        async_store = _async_api_key_storage.get()
        if async_store is not None:
            async_store.clear()
        return
    name = str(env_var_name)
    store = getattr(_thread_api_key_storage, "keys", None)
    if store is not None and name in store:
        del store[name]
    async_store = _async_api_key_storage.get()
    if async_store is not None and name in async_store:
        del async_store[name]


# ── Per-thread LLM provider/model override ────────────────────────────
# web.console._apply_llm_overrides calls these so a single request can
# force a different provider/model without touching os.environ. The
# resolve_openai_compatible_settings() helper consults these values
# before falling back to the config file.
_thread_llm_overrides: dict[str, str] = {}


def set_thread_llm_overrides(
    provider: str | None = None,
    model: str | None = None,
    data_provider: str | None = None,
    data_model: str | None = None,
) -> None:
    """Install per-request provider/model overrides (thread-local).

    ``data_provider`` / ``data_model`` (ADR-0026) 是“数据准备/工具”槽位:
    思考模型 (deepseek-reasoner / qwen3 思考模式) 不支持 tool_choice, 由
    DataPrep 优先使用 data 槽的 chat 模型执行工具调用。
    """
    if provider is not None:
        _thread_llm_overrides["provider"] = str(provider)
    if model is not None:
        _thread_llm_overrides["model"] = str(model)
    if data_provider is not None:
        _thread_llm_overrides["data_provider"] = str(data_provider)
    if data_model is not None:
        _thread_llm_overrides["data_model"] = str(data_model)


def clear_thread_llm_overrides() -> None:
    """Drop per-thread provider/model overrides."""
    _thread_llm_overrides.pop("provider", None)
    _thread_llm_overrides.pop("model", None)
    _thread_llm_overrides.pop("data_provider", None)
    _thread_llm_overrides.pop("data_model", None)


def get_thread_llm_overrides() -> dict[str, str]:
    """Return a copy of the current per-thread provider/model overrides."""
    return dict(_thread_llm_overrides)


def get_thread_api_key(env_var_name: str) -> str | None:
    """Return the per-thread key for *env_var_name* or ``None``."""
    name = str(env_var_name)
    store = getattr(_thread_api_key_storage, "keys", None)
    if store is not None and name in store:
        return store[name]
    async_store = _async_api_key_storage.get()
    if async_store is not None and name in async_store:
        return async_store[name]
    return None


def require_llm_api_key(provider: str) -> tuple[str, str]:
    """Return ``(api_key, env_var_label)`` for the given provider.

    Lookup order (first non-empty wins):

    1. Per-thread / per-context key set via :func:`set_thread_api_key`.
    2. ``os.environ`` — only used as a process-startup fallback.

    Raises:
        MissingAPIKeyError: when no key is available from any source.
    """
    provider_key = str(provider or "").lower()
    spec = provider_spec(provider_key)
    thread_store = getattr(_thread_api_key_storage, "keys", None)
    async_store = _async_api_key_storage.get()
    for name in spec.api_key_envs:
        if thread_store and name in thread_store and thread_store[name]:
            return thread_store[name], name
        if async_store and name in async_store and async_store[name]:
            return async_store[name], name
    for name in spec.api_key_envs:
        value = os.environ.get(name)
        if value:
            return value, name
    label = " or ".join(spec.api_key_envs)
    raise MissingAPIKeyError(
        f"未找到 LLM provider={provider_key!r} 的 API key "
        f"(尝试: {label})。请在请求头 X-LLM-API-Key 提供, "
        "或在环境中导出对应变量。"
    )


_ROLE_ALIASES = {
    "human": "user",
    "ai": "assistant",
}


@dataclass(frozen=True)
class OpenAICompatibleSettings:
    provider: str
    api_key: str | None
    api_key_env: str
    base_url: str | None = None


def _llm_disabled() -> bool:
    """Return True when callers explicitly request deterministic offline mode."""
    return os.environ.get("ATA_DISABLE_LLM", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _api_key_or_placeholder(value: str | None) -> str:
    """Allow lazy client construction; real auth still fails at call time."""
    return value or "missing-api-key"


def resolve_openai_compatible_settings(provider: str) -> OpenAICompatibleSettings:
    """Resolve API settings for providers served through the OpenAI SDK.

    API key lookup order: per-thread key (set via :func:`set_thread_api_key`)
    → ``os.environ`` fallback.
    """
    provider_key = str(provider or "").lower()
    spec = provider_spec(provider_key)
    # 1) Per-thread / context key wins.
    thread_store = getattr(_thread_api_key_storage, "keys", None)
    async_store = _async_api_key_storage.get()
    api_key: str | None = None
    api_key_env = ""
    for name in spec.api_key_envs:
        if thread_store and thread_store.get(name):
            api_key = thread_store[name]
            api_key_env = name
            break
        if async_store and async_store.get(name):
            api_key = async_store[name]
            api_key_env = name
            break
    # 2) Fallback to process env (only used at startup, never written to).
    if not api_key:
        api_key, api_key_env = first_env_value(spec.api_key_envs)
    return OpenAICompatibleSettings(
        provider=provider_key,
        api_key=api_key,
        api_key_env=api_key_env,
        base_url=resolve_base_url(spec),
    )


class _ThinkTagSplitter:
    """把 token 增量流按 <think>/</think> (<thinking>/</thinking>) 标签拆成双通道。

    标签可能跨多个 chunk 边界 (chunk1 以 ``<th`` 结束、chunk2 以 ``ink>`` 开始);
    本状态机持有未完成的标签前缀, 直到标签完整出现或被证伪, 标签本身不输出。
    标签外文本 → ``text``, 标签内文本 → ``thought``。
    """

    __slots__ = ("state", "_pending")

    OPEN_TAGS = ("<think>", "<thinking>")
    CLOSE_TAGS = ("</think>", "</thinking>")

    def __init__(self) -> None:
        self.state = "text"  # "text" (标签外) | "thought" (标签内)
        self._pending = ""  # 跨 chunk 的未完成标签前缀

    def feed(self, text: str) -> Iterator[tuple[str, str]]:
        """喂入一段正文增量, 产出 (channel, piece) 增量; channel ∈ {"text", "thought"}。"""
        data = self._pending + text
        self._pending = ""
        while data:
            if self.state == "text":
                tags, emit, next_state = self.OPEN_TAGS, "text", "thought"
            else:
                tags, emit, next_state = self.CLOSE_TAGS, "thought", "text"

            # 最早的完整标签
            complete_pos, complete_len = -1, 0
            for tag in tags:
                pos = data.find(tag)
                if pos != -1 and (complete_pos == -1 or pos < complete_pos):
                    complete_pos, complete_len = pos, len(tag)
            # 末尾未完成的标签前缀 (只可能是后缀)
            pending_pos = -1
            for tag in tags:
                for k in range(1, len(tag)):
                    if data.endswith(tag[:k]):
                        pos = len(data) - k
                        if pending_pos == -1 or pos < pending_pos:
                            pending_pos = pos

            if complete_pos != -1 and (
                pending_pos == -1 or complete_pos <= pending_pos
            ):
                if complete_pos > 0:
                    yield emit, data[:complete_pos]
                data = data[complete_pos + complete_len :]
                self.state = next_state
            elif pending_pos != -1:
                if pending_pos > 0:
                    yield emit, data[:pending_pos]
                self._pending = data[pending_pos:]
                return
            else:
                yield emit, data
                data = ""

    def finalize(self) -> Iterator[tuple[str, str]]:
        """流结束时冲刷残留的 pending 片段 (异常截断的标签按当前通道输出)。"""
        if self._pending:
            yield self.state, self._pending
            self._pending = ""


def openai_compatible_model_info() -> dict[str, Any]:
    """AutoGen model metadata for OpenAI-compatible non-OpenAI providers."""
    return {
        "vision": False,
        "function_calling": True,
        "json_output": False,
        "family": "unknown",
        "structured_output": False,
    }


def llm_api_key_configured(provider: str) -> bool:
    """Return whether the configured provider has an API key available."""
    provider_key = str(provider or "").lower()
    if provider_key == "anthropic":
        return bool(
            get_thread_api_key("ANTHROPIC_API_KEY")
            or os.environ.get("ANTHROPIC_API_KEY")
        )
    return bool(resolve_openai_compatible_settings(provider_key).api_key)


class LLMClient:
    """LLM 客户端 — DeepSeek 优先, 支持降级"""

    def __init__(
        self,
        provider: str | None = None,
        model: str | None = None,
        temperature: float | None = None,
    ):
        cfg = config.get_all()
        # 用户在前端选的 provider/model (per-request thread override) 优先于 config,
        # 这样 web 请求里任何无参 LLMClient() 都尊重用户选择 (多供应商按需切换).
        thread_override = get_thread_llm_overrides()
        configured_provider = str(
            thread_override.get("provider") or cfg.get("llm_provider", "qwen")
        ).lower()
        self.provider = str(provider or configured_provider).lower()
        spec = provider_spec(self.provider)
        configured_model = cfg.get("llm_model") or cfg.get("deep_think_llm")
        if model is not None:
            self.model = model
        elif thread_override.get("model"):
            self.model = thread_override["model"]
        elif provider is not None and self.provider != configured_provider:
            self.model = spec.default_model
        else:
            self.model = configured_model or spec.default_model
        self.temperature = (
            temperature if temperature is not None else cfg.get("temperature", 0.1)
        )
        self.timeout_seconds = float(os.environ.get("ATA_LLM_TIMEOUT_SECONDS", "60"))
        self._client = None
        # 熔断器: 进程级单例, 按 provider 分桶 (跨请求共享 state, 见 ADR-0004).
        # 阈值/冷却秒数由环境变量控制 (ATA_LLM_CIRCUIT_THRESHOLD / RESET).
        self._circuit_breaker = _get_circuit_breaker(self.provider)

    @property
    def client(self) -> OpenAI:
        """懒加载 OpenAI 兼容客户端"""
        if self._client is not None:
            return self._client

        if self.provider == "anthropic":
            # Anthropic 使用独立的 anthropic SDK (非 OpenAI 兼容)
            try:
                from anthropic import Anthropic
            except ImportError:
                raise ImportError("anthropic provider requires `pip install anthropic`")
            # 2026-08-08: per-thread key 优先 (web 每请求 key 隔离), 不再只读 env
            api_key = get_thread_api_key("ANTHROPIC_API_KEY") or os.environ.get(
                "ANTHROPIC_API_KEY", ""
            )
            self._client = Anthropic(api_key=api_key)
            return self._client

        settings = resolve_openai_compatible_settings(self.provider)
        kwargs: dict[str, Any] = {
            "api_key": _api_key_or_placeholder(settings.api_key),
            "timeout": self.timeout_seconds,
        }
        if settings.base_url:
            kwargs["base_url"] = settings.base_url
        self._client = OpenAI(**kwargs)

        return self._client

    @staticmethod
    def _normalize_messages(messages: Sequence[Any]) -> list[dict[str, str]]:
        """Accept LangChain-style tuples and return provider-safe chat messages."""
        normalized: list[dict[str, str]] = []
        for message in messages:
            if isinstance(message, dict):
                role = str(message.get("role", "user"))
                content = message.get("content", "")
            elif isinstance(message, tuple) and len(message) == 2:
                role, content = message
            else:
                raise TypeError(f"Unsupported message format: {type(message).__name__}")

            role = _ROLE_ALIASES.get(str(role), str(role))
            if role not in {"system", "user", "assistant", "tool"}:
                raise ValueError(f"Unsupported message role: {role}")
            normalized.append({"role": role, "content": str(content)})
        return normalized

    def _build_structured_messages(
        self,
        messages: list[dict[str, str]],
        response_format: type,
    ) -> list[dict[str, str]]:
        """Ask providers without native JSON schema support for raw JSON."""
        schema = response_format.model_json_schema()
        instruction = (
            "You must respond with valid JSON only. Do not wrap it in markdown. "
            "The JSON must conform to this schema: "
            f"{json.dumps(schema, ensure_ascii=False)}"
        )
        return [*messages, {"role": "system", "content": instruction}]

    def _native_json_schema_supported(self) -> bool:
        """True when the current provider accepts ``response_format=json_schema``."""
        from .provider_registry import provider_spec

        try:
            return provider_spec(self.provider).native_json_schema
        except Exception:
            return True

    def _call_openai(
        self,
        kwargs: dict[str, Any],
        response_format: type | None = None,
        *,
        use_native_response_format: bool = True,
    ) -> str:
        """调用 OpenAI 兼容 API"""
        if response_format is not None and use_native_response_format:
            if self._native_json_schema_supported():
                kwargs["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": response_format.__name__,
                        "strict": True,
                        "schema": response_format.model_json_schema(),
                    },
                }
            else:
                # 供应商只认 json_object (如 MiniMax) — 用 json_object + 把 schema
                # 内嵌进 system message, 否则 400 "response_format type unavailable".
                kwargs["messages"] = self._build_structured_messages(
                    kwargs["messages"], response_format
                )
                kwargs["response_format"] = {"type": "json_object"}
        elif response_format is not None:
            kwargs["messages"] = self._build_structured_messages(
                kwargs["messages"], response_format
            )

        response = self.client.chat.completions.create(**kwargs)
        usage = getattr(response, "usage", None)
        if usage is not None:
            self._record_usage(
                input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                output_tokens=getattr(usage, "completion_tokens", 0) or 0,
            )
        content = response.choices[0].message.content or ""

        if response_format is not None:
            return self._parse_structured(content, response_format)

        return content

    def _dispatch(
        self,
        kwargs: dict[str, Any],
        response_format: type | None = None,
    ) -> Any:
        """根据 provider 选择底层调用; 走熔断器, 不走重试。"""
        if self.provider == "anthropic":
            return self._call_anthropic(kwargs, response_format=response_format)
        return self._call_openai(kwargs, response_format=response_format)

    @retry_with_backoff(max_attempts=4, base_delay=1.0, max_delay=30.0)
    def _do_call(
        self,
        kwargs: dict[str, Any],
        response_format: type | None = None,
    ) -> Any:
        """弹性调用入口: 熔断器 → 底层 provider 调用, 外层再套指数退避重试。"""
        return self._circuit_breaker.call(
            self._dispatch, kwargs, response_format=response_format
        )

    def _call_anthropic(
        self, kwargs: dict[str, Any], response_format: type | None = None
    ) -> str:
        """调用 Anthropic API"""
        import json

        # 转换消息格式: OpenAI → Anthropic
        system_msg = None
        anthropic_messages = []
        for m in kwargs["messages"]:
            if m["role"] == "system":
                system_msg = m["content"]
            else:
                anthropic_messages.append(
                    {
                        "role": "user" if m["role"] == "user" else "assistant",
                        "content": m["content"],
                    }
                )

        if response_format is not None:
            system_msg = (
                f"{system_msg}\n\nYou must respond with valid JSON conforming to "
                f"this schema: {json.dumps(response_format.model_json_schema(), ensure_ascii=False)}"
            )

        params = {
            "model": kwargs["model"],
            "max_tokens": kwargs.get("max_tokens", 4096),
            "messages": anthropic_messages,
        }
        if system_msg:
            params["system"] = system_msg

        response = self.client.messages.create(**params)
        usage = getattr(response, "usage", None)
        if usage is not None:
            self._record_usage(
                input_tokens=getattr(usage, "input_tokens", 0) or 0,
                output_tokens=getattr(usage, "output_tokens", 0) or 0,
            )
        content = response.content[0].text if response.content else ""

        if response_format is not None:
            return self._parse_structured(content, response_format)

        return content

    @staticmethod
    def _parse_structured(content: str, response_format: type) -> Any:
        """解析 JSON 到 Pydantic"""
        try:
            text = content.strip()
            # 推理模型 (MiniMax M2.7 / DeepSeek-reasoner) 会在输出前后包
            # <think>...</think> 推理块, 解析前必须先剥离.
            if text.startswith("<think>"):
                end = text.find("</think>")
                if end != -1:
                    text = text[end + len("</think>") :].strip()
            if text.startswith("```"):
                text = text.strip("`").strip()
                if text.lower().startswith("json"):
                    text = text[4:].strip()
            parsed = json.loads(text)
            return response_format.model_validate(parsed)
        except Exception as e:
            raise ValueError(f"Failed to parse structured output: {e}") from e

    def _record_usage(self, *, input_tokens: int, output_tokens: int) -> None:
        """Record token usage to Prometheus metrics + cost tracker.

        Telemetry must never break a call — swallow any failure.
        """
        try:
            from ..web.metrics import METRICS
            from .cost_tracker import COST_TRACKER

            METRICS.inc_llm_tokens(self.provider, input_tokens, output_tokens)
            COST_TRACKER.record(
                agent=self.provider,
                input_tokens=int(input_tokens),
                output_tokens=int(output_tokens),
                model=self.model,
            )
        except Exception:  # pragma: no cover - telemetry is best-effort
            pass

    def _failover_providers(self) -> list[str]:
        """候选降级 provider: 有 API key + 熔断未开 + 非当前 provider."""
        from .provider_registry import valid_providers

        current = str(self.provider or "").lower()
        candidates: list[str] = []
        for name in sorted(valid_providers()):
            if name == current:
                continue
            try:
                require_llm_api_key(name)
            except MissingAPIKeyError:
                continue
            if _get_circuit_breaker(name).state == "open":
                continue
            candidates.append(name)
        return candidates

    def _call_with_failover(
        self,
        messages: Sequence[Any],
        response_format: type | None = None,
        temperature: float | None = None,
        max_tokens: int = 4096,
    ) -> Any:
        """主 provider 重试耗尽后, 逐候选 provider 各试一次 (不重试, 控成本).

        只 failover 到 OpenAI 兼容端点 (避免 Anthropic SDK 混用); 每次用该
        provider 的 default_model。失败返回 None, 由调用方 raise 原始异常。
        """
        from .provider_registry import provider_spec

        last_exc: Exception | None = None
        for name in self._failover_providers():
            spec = provider_spec(name)
            if not spec.openai_compatible:
                continue
            try:
                logger.warning("LLM failover: %s -> %s", self.provider, name)
                client = LLMClient(provider=name, model=spec.default_model)
                return client.chat(
                    messages,
                    response_format=response_format,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    _allow_failover=False,
                )
            except Exception as exc:
                last_exc = exc
                logger.warning("failover to %s failed: %s", name, exc)
                continue
        if last_exc is not None:
            logger.warning("LLM failover exhausted (all candidates failed)")
        return None

    def chat(
        self,
        messages: Sequence[Any],
        response_format: type | None = None,
        temperature: float | None = None,
        max_tokens: int = 4096,
        _allow_failover: bool = True,
        use_cache: bool = True,
    ) -> Any:
        """调用 LLM 聊天

        Args:
            messages: [{"role": "system", "content": "..."}, {"role": "user", "content": "..."}]
            response_format: Pydantic 模型 (用 structured output)
            temperature: 采样温度
            max_tokens: 最大 token 数
            _allow_failover: 主 provider 失败后是否降级到其他 provider
                (内部 failover 调用传 False 防递归)。
            use_cache: 是否走 LLM 响应缓存 (默认 True; 被
                :class:`LLMResponseCache` 自动跳过 streaming /
                function-call / 高温采样场景)。

        Returns:
            如果指定了 response_format, 返回 Pydantic 实例;
            否则返回 str.
        """
        if _llm_disabled():
            raise RuntimeError("LLM calls disabled by ATA_DISABLE_LLM")

        normalized_messages = self._normalize_messages(messages)
        effective_temp = temperature or self.temperature
        kwargs = {
            "model": self.model,
            "messages": normalized_messages,
            "temperature": effective_temp,
            "max_tokens": max_tokens,
        }

        # Metrics: count one LLM call (success / error) for the
        # /api/v1/system/metrics endpoint. The import is lazy so the
        # web layer is not loaded when the LLM client is used in
        # non-web contexts (CLI, backtests, scripts).
        from ..web.metrics import METRICS

        provider = str(self.provider or "unknown")
        outcome: str | None = None

        # ── LLM Response Cache (P1 优化) ──
        # 仅在: 未带 response_format / 未带 tool_calls / 温度 ≤ 0.5 时尝试命中;
        # 这些条件由 ``LLMResponseCache.should_skip`` 集中判断, 命中就直接返回
        # 缓存的 str, 不走 _do_call / 熔断 / failover。
        try:
            from .response_cache import LLMResponseCache

            cache = LLMResponseCache.get_default()
            has_tool_calls = any(
                isinstance(m, dict) and (m.get("tool_calls") or m.get("function_call"))
                for m in normalized_messages
            )
            skip_reason = cache.should_skip(
                temperature=effective_temp,
                has_response_format=response_format is not None,
                has_tool_calls=has_tool_calls,
                use_cache=use_cache,
            )
            if skip_reason is None:
                cached = cache.get(
                    provider=provider,
                    model=self.model,
                    temperature=effective_temp,
                    messages=normalized_messages,
                )
                if cached is not None:
                    outcome = "cache_hit"
                    METRICS.inc_llm_call(provider, "cache_hit")
                    return cached
        except Exception as cache_exc:  # noqa: BLE001 — 缓存任何异常都不应阻塞主流程
            logger.debug(
                "llm_response_cache.get failed (%s); proceeding to live call", cache_exc
            )

        try:
            try:
                result = self._do_call(kwargs, response_format=response_format)
            except BadRequestError as e:
                message = str(e)
                if response_format is not None and "response_format" in message:
                    logger.warning(
                        "Provider rejected native structured output; retrying JSON prompt mode: %s",
                        e,
                    )
                    fallback_kwargs = {
                        "model": self.model,
                        "messages": normalized_messages,
                        "temperature": temperature or self.temperature,
                        "max_tokens": max_tokens,
                    }
                    # 回退路径同样走熔断器 — 之前直接调 _call_openai 绕过, 持续
                    # 故障时熔断不生效
                    result = self._circuit_breaker.call(
                        self._call_openai,
                        fallback_kwargs,
                        response_format=response_format,
                        use_native_response_format=False,
                    )
                    outcome = "ok"
                    return result
                outcome = "error"
                logger.error("LLM call failed: %s", e)
                raise
            except Exception as e:
                outcome = "error"
                logger.error("LLM call failed: %s", e)
                # 客户端/业务错误 (ValueError) 是代码问题, 不是供应商故障 —
                # 不应触发 provider failover (换了供应商也会同样报错).
                if _allow_failover and not isinstance(e, ValueError):
                    result = self._call_with_failover(
                        normalized_messages,
                        response_format=response_format,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                    if result is not None:
                        outcome = "ok"
                        return result
                raise
            else:
                outcome = "ok"
                # 把成功响应写回缓存 (结构化输出 response_format 在 should_skip 已跳过,
                # 这里仅缓存纯 str 输出, 避免 Pydantic 实例序列化的坑)
                if response_format is None and isinstance(result, str) and result:
                    try:
                        from .response_cache import LLMResponseCache

                        LLMResponseCache.get_default().store(
                            provider=provider,
                            model=self.model,
                            temperature=effective_temp,
                            messages=normalized_messages,
                            response=result,
                        )
                    except Exception as cache_exc:  # noqa: BLE001
                        logger.debug(
                            "llm_response_cache.store failed (%s); ignoring",
                            cache_exc,
                        )
                return result
        finally:
            if outcome is not None:
                METRICS.inc_llm_call(provider, outcome)

    def chat_stream(
        self,
        messages: Sequence[Any],
        temperature: float | None = None,
        max_tokens: int = 4096,
        tools: list[dict[str, Any]] | None = None,
    ) -> Generator[tuple[str, Any], None, dict[str, Any]]:
        """流式调用 LLM 聊天 (支持原生 function calling, ADR-0029).

        Yields:
            ("text", chunk)         正文 token 增量
            ("thought", chunk)      推理 token 增量
            ("tool_call", dict)     完整工具调用 ``{"id", "name", "arguments"}``
                                    (模型原生 tool_calls, stream 结束后逐条 yield)
        StopIteration.value 返回 dict:
            {"content": str, "thought": str, "usage": dict, "model": str,
             "tool_calls": list[dict]}

        Args:
            tools: OpenAI 工具 schema 列表 (``[{"type": "function",
                "function": {"name", "description", "parameters"}}]``);
                传了 LLM 才能原生触发 function calling。

        Raises:
            CircuitOpenError   熔断器 open 时
            MissingAPIKeyError 无 API key 时
            底层 API 异常原样抛出（不做 retry / failover / response-cache —
            流式中途重试会重复已发出的 token, 因此本方法不套用
            retry_with_backoff / provider failover / LLMResponseCache）

        实现说明:
            - OpenAI 兼容 provider: ``stream=True``, 逐 chunk 取
              ``delta.content`` (text) 与 ``delta.reasoning_content`` (thought,
              部分 SDK 经 ``delta.model_extra`` 暴露); content 内嵌
              <think>/<thinking> 标签由 :class:`_ThinkTagSplitter` 状态机拆分;
              ``delta.tool_calls`` 按 index 分片累积 (name/arguments 跨 chunk)。
            - Anthropic provider: 遍历 ``content_block_delta`` 事件
              (text_delta / thinking_delta / tool_use); 若 SDK 不支持事件式
              流式, 降级为一次非流式调用。
            - usage: 优先取流式最后 chunk 的 usage, 收集到后调用
              ``_record_usage`` (与 :meth:`chat` 一致)。
        """
        if _llm_disabled():
            raise RuntimeError("LLM calls disabled by ATA_DISABLE_LLM")

        normalized_messages = self._normalize_messages(messages)
        effective_temp = temperature if temperature is not None else self.temperature
        kwargs = {
            "model": self.model,
            "messages": normalized_messages,
            "temperature": effective_temp,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools

        # 熔断入口检查 — 复用 CircuitBreaker.call 的 open → half_open / 拒绝语义。
        # 生成器体在首次 next() 才执行, 这里显式复刻 gate 逻辑。
        breaker = self._circuit_breaker
        if breaker.state == "open":
            with breaker._lock:
                elapsed = (
                    breaker._clock() - breaker._last_failure_at
                    if breaker._last_failure_at is not None
                    else float("inf")
                )
                if elapsed > breaker._reset_timeout:
                    breaker._state = "half_open"
                    logger.info("circuit breaker → half_open")
                else:
                    breaker.metrics["rejected"] += 1
                    raise CircuitOpenError("LLM circuit open, refusing call")

        try:
            if self.provider == "anthropic":
                result = yield from self._stream_anthropic(kwargs)
            else:
                result = yield from self._stream_openai(kwargs)
        except GeneratorExit:
            # 消费者提前放弃流: 请求可能已完成, 不算失败
            raise
        except BaseException:  # noqa: BLE001 — 熔断需要捕获所有异常以计失败
            with breaker._lock:
                breaker.metrics["failure"] += 1
                breaker._failure_count += 1
                if (
                    breaker._state == "half_open"
                    or breaker._failure_count >= breaker._failure_threshold
                ):
                    breaker._state = "open"
                    breaker._last_failure_at = breaker._clock()
                    logger.error(
                        "circuit breaker → open (failures=%s)", breaker._failure_count
                    )
            raise
        else:
            with breaker._lock:
                breaker.metrics["success"] += 1
                breaker._failure_count = 0
                breaker._state = "closed"
            return result

    def _stream_openai(
        self, kwargs: dict[str, Any]
    ) -> Generator[tuple[str, Any], None, dict[str, Any]]:
        """OpenAI 兼容 provider 的流式实现 (chat_stream 的分支)."""
        content_parts: list[str] = []
        thought_parts: list[str] = []
        usage: dict[str, int] | None = None
        # ADR-0029: 原生 function calling — delta.tool_calls 按 index 分片累积
        pending_tool_calls: dict[int, dict[str, Any]] = {}
        tool_calls_order: list[int] = []

        call_kwargs = {
            **kwargs,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        try:
            response = self.client.chat.completions.create(**call_kwargs)
        except TypeError:
            # 部分 provider 不认 stream_options → 去掉重试一次
            call_kwargs.pop("stream_options")
            response = self.client.chat.completions.create(**call_kwargs)

        splitter = _ThinkTagSplitter()
        for chunk in response:
            chunk_usage = getattr(chunk, "usage", None)
            if chunk_usage is not None:
                # 最终 usage 优先取流式最后带 usage 的 chunk (include_usage)
                usage = {
                    "input_tokens": getattr(chunk_usage, "prompt_tokens", 0) or 0,
                    "output_tokens": getattr(chunk_usage, "completion_tokens", 0) or 0,
                }
            if not getattr(chunk, "choices", None):
                continue  # 纯 usage 收尾 chunk
            delta = chunk.choices[0].delta
            text = delta.content or ""
            for kind, piece in splitter.feed(text):
                if not piece:
                    continue
                yield kind, piece
                if kind == "text":
                    content_parts.append(piece)
                else:
                    thought_parts.append(piece)
            # reasoning_content 通道 (DeepSeek R1 等; 部分 SDK 经 model_extra 暴露)
            reasoning = getattr(delta, "reasoning_content", None)
            if reasoning is None:
                reasoning = (getattr(delta, "model_extra", None) or {}).get(
                    "reasoning_content"
                )
            if reasoning:
                yield "thought", reasoning
                thought_parts.append(reasoning)
            # ADR-0029: 原生 tool_calls 分片累积 (name/arguments 跨 chunk 拼接)
            tool_deltas = getattr(delta, "tool_calls", None)
            if tool_deltas:
                for tc in tool_deltas:
                    idx = int(getattr(tc, "index", 0) or 0)
                    if idx not in pending_tool_calls:
                        pending_tool_calls[idx] = {
                            "id": "",
                            "name": "",
                            "arguments": "",
                        }
                        tool_calls_order.append(idx)
                    slot = pending_tool_calls[idx]
                    if getattr(tc, "id", None):
                        slot["id"] = tc.id
                    fn = getattr(tc, "function", None)
                    if fn is not None:
                        if getattr(fn, "name", None):
                            slot["name"] = fn.name
                        if getattr(fn, "arguments", None):
                            slot["arguments"] += fn.arguments
        for kind, piece in splitter.finalize():
            if not piece:
                continue
            yield kind, piece
            if kind == "text":
                content_parts.append(piece)
            else:
                thought_parts.append(piece)

        # 模型选择了工具调用 → 完整 tool_calls 逐条 yield (供框架执行)
        tool_calls: list[dict[str, Any]] = []
        for idx in tool_calls_order:
            tc = pending_tool_calls[idx]
            if tc["name"]:
                tool_calls.append(tc)
                yield "tool_call", dict(tc)

        if usage is not None:
            self._record_usage(
                input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"]
            )
        return {
            "content": "".join(content_parts),
            "thought": "".join(thought_parts),
            "usage": usage,
            "model": self.model,
            "tool_calls": tool_calls,
        }

    def _stream_anthropic(
        self, kwargs: dict[str, Any]
    ) -> Generator[tuple[str, str], None, dict[str, Any]]:
        """Anthropic provider 的流式实现 (chat_stream 的分支)。"""
        content_parts: list[str] = []
        thought_parts: list[str] = []
        usage: dict[str, int] | None = None

        # 消息转换: 复用 _call_anthropic 思路 (system 提取 + 角色映射)
        system_msg = None
        anthropic_messages = []
        for m in kwargs["messages"]:
            if m["role"] == "system":
                system_msg = m["content"]
            else:
                anthropic_messages.append(
                    {
                        "role": "user" if m["role"] == "user" else "assistant",
                        "content": m["content"],
                    }
                )
        params = {
            "model": kwargs["model"],
            "max_tokens": kwargs.get("max_tokens", 4096),
            "messages": anthropic_messages,
        }
        if system_msg:
            params["system"] = system_msg

        try:
            response = self.client.messages.create(**params, stream=True)
        except TypeError:
            # 旧版 anthropic SDK 不支持事件式流式 → 降级为一次非流式调用
            logger.warning(
                "anthropic SDK does not support event streaming; "
                "falling back to one-shot call"
            )
            response = self.client.messages.create(**params)
            resp_usage = getattr(response, "usage", None)
            if resp_usage is not None:
                usage = {
                    "input_tokens": getattr(resp_usage, "input_tokens", 0) or 0,
                    "output_tokens": getattr(resp_usage, "output_tokens", 0) or 0,
                }
            for block in response.content:
                if block.type == "text":
                    yield "text", block.text
                    content_parts.append(block.text)
                elif block.type == "thinking":
                    yield "thought", block.thinking
                    thought_parts.append(block.thinking)
            if usage is not None:
                self._record_usage(
                    input_tokens=usage["input_tokens"],
                    output_tokens=usage["output_tokens"],
                )
            return {
                "content": "".join(content_parts),
                "thought": "".join(thought_parts),
                "usage": usage,
                "model": self.model,
            }

        for event in response:
            if event.type == "content_block_delta":
                delta = event.delta
                if delta.type == "thinking_delta":
                    yield "thought", delta.thinking
                    thought_parts.append(delta.thinking)
                elif delta.type == "text_delta":
                    yield "text", delta.text
                    content_parts.append(delta.text)
            elif event.type == "message_delta":
                event_usage = getattr(event, "usage", None)
                if event_usage is not None:
                    usage = {
                        "input_tokens": getattr(event_usage, "input_tokens", 0) or 0,
                        "output_tokens": getattr(event_usage, "output_tokens", 0) or 0,
                    }

        if usage is not None:
            self._record_usage(
                input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"]
            )
        return {
            "content": "".join(content_parts),
            "thought": "".join(thought_parts),
            "usage": usage,
            "model": self.model,
        }

    def invoke(
        self, messages: Sequence[Any], response_format: type | None = None
    ) -> str | Any:
        """便捷调用方法"""
        return self.chat(messages, response_format=response_format)

    def as_langchain_chat_model(self):
        """Return a LangChain chat model for LangGraph prebuilt agents."""
        if _llm_disabled():
            raise RuntimeError("LLM calls disabled by ATA_DISABLE_LLM")

        if self.provider == "anthropic":
            from langchain_anthropic import ChatAnthropic

            return ChatAnthropic(
                model=self.model,
                temperature=self.temperature,
                api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
            )

        from langchain_openai import ChatOpenAI

        if self.provider == "openai":
            return ChatOpenAI(
                model=self.model,
                temperature=self.temperature,
                api_key=resolve_openai_compatible_settings("openai").api_key or "",
                timeout=self.timeout_seconds,
            )

        settings = resolve_openai_compatible_settings(self.provider)
        return ChatOpenAI(
            model=self.model,
            temperature=self.temperature,
            api_key=settings.api_key or "",
            base_url=settings.base_url or "",
            timeout=self.timeout_seconds,
        )


def create_llm(
    provider: str | None = None,
    model: str | None = None,
    temperature: float | None = None,
) -> LLMClient:
    """工厂函数创建 LLM 客户端"""
    return LLMClient(provider=provider, model=model, temperature=temperature)
