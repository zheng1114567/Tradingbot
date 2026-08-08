"""Web console security helpers — per-IP rate limit + client IP resolution.

Extracted from ``web.console`` to keep that file focused on streaming and
routing. The helpers here are deliberately dependency-free (no FastAPI
imports) so they can be unit-tested without spinning up an app.

Design notes
------------
* Open-source project: no auth token. Listeners are expected to sit behind
  a reverse proxy (nginx / Caddy / cloud LB) that handles authentication
  and TLS. The web console itself is unauthenticated and binds to the
  loopback interface by convention; expose via the proxy if remote access
  is needed.
* Rate limiting uses a per-IP fixed-window counter, not a true sliding
  window. It is intentionally lightweight (in-memory ``dict``) — for a
  real multi-replica deployment swap in Redis. The limit applies to the
  expensive endpoints only (``/api/rt`` and ``/api/rt/audit``) so cheap
  reads stay uncapped.
* Every rejection emits a structured error so the front-end can render a
  useful message rather than a bare 429.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any


# ----- Per-IP rate limit --------------------------------------------------


# 昂贵端点: 圆桌 run / preview / audit (含 legacy /api/rt*)
_RT_PATHS = frozenset(
    {
        "/api/rt",
        "/api/rt/preview",
        "/api/rt/audit",
        "/api/v1/roundtable/run",
        "/api/v1/roundtable/preview",
        "/api/v1/roundtable/audit",
        "/api/v1/reflection/audit",  # 反思审计 — 同为贵 LLM 调用, 共用 15/min 配额
    }
)
_DATA_PATHS = frozenset(
    {
        "/api/v1/data/cache/refresh",
        "/api/cache/refresh",
        "/api/v1/scan/stream",
        "/api/v1/data/health",
    }
)
# 会话资源路径: 写 (DELETE/POST) 限流, 读 (GET) 放行
_CONVERSATION_PATHS_PREFIX = (
    "/api/conversations/",
    "/api/v1/roundtable/conversations/",
)
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass
class _Bucket:
    """Per-IP sliding counters for one endpoint family."""

    window_seconds: float
    max_requests: int
    hits: deque[float] = field(default_factory=deque)

    def allow(self, now: float) -> tuple[bool, int]:
        """Return ``(ok, retry_after_seconds)``.

        ``retry_after_seconds`` is ``0`` when ``ok`` is True; otherwise
        it is the number of seconds until the oldest hit in the window
        expires (a lower bound, since the caller should retry on the
        next bucket boundary).
        """
        cutoff = now - self.window_seconds
        while self.hits and self.hits[0] < cutoff:
            self.hits.popleft()
        if len(self.hits) >= self.max_requests:
            retry = max(1, int(self.window_seconds - (now - self.hits[0])))
            return False, retry
        self.hits.append(now)
        return True, 0


class RateLimiter:
    """Thread-safe per-IP rate limiter with a fixed-size per-route map.

    Configuration is per-endpoint-family rather than per-route so callers
    can express policy like "roundtable calls are expensive" without
    enumerating every URL. The default limits below were chosen to be
    permissive for interactive single-user use and tight enough to stop
    obvious abuse:

    * ``/api/rt`` and ``/api/rt/audit`` (and the matching ``/api/v1`` paths):
      15 calls / minute / IP — enough for a real-user session to chain
      preview → run → audit → re-run without bumping the cap, while still
      making brute-force abuse expensive. Bump via
      ``ATA_RT_RATE_LIMIT_PER_MIN`` if your workflow needs more headroom.
    * everything else: 60 calls / minute / IP (still per-IP, just
      generous — these endpoints are read-mostly). Bump via
      ``ATA_DATA_RATE_LIMIT_PER_MIN`` for the ``data`` family.

    Previous default was 6/min — too tight for the natural preview→run→
    audit→re-run cadence of the v6 console, which surfaced as 429s on a
    single user-session. 15/min matches "human-paced" usage.
    """

    DEFAULT_LIMITS: dict[str, tuple[float, int]] = {
        # (window_seconds, max_requests)
        "rt": (
            60.0,
            15,
        ),  # 圆桌 run/preview/audit — 默认 15/min (ATA_RT_RATE_LIMIT_PER_MIN 可调)
        "data": (60.0, 15),  # 缓存刷新 — 默认 15/min (ATA_DATA_RATE_LIMIT_PER_MIN 可调)
        "write": (60.0, 30),  # 写操作 — 防止误操作轰炸
        "default": (60.0, 60),
    }

    ENV_OVERRIDES: dict[str, str] = {
        "rt": "ATA_RT_RATE_LIMIT_PER_MIN",
        "data": "ATA_DATA_RATE_LIMIT_PER_MIN",
    }

    def __init__(self, limits: dict[str, tuple[float, int]] | None = None) -> None:
        if limits is None:
            limits = self._limits_from_env(self.DEFAULT_LIMITS)
        self._limits = dict(limits)
        self._buckets: dict[tuple[str, str], _Bucket] = defaultdict(
            lambda: _Bucket(window_seconds=60.0, max_requests=60)
        )
        self._lock = threading.Lock()

    @classmethod
    def _limits_from_env(
        cls, base: dict[str, tuple[float, int]]
    ) -> dict[str, tuple[float, int]]:
        merged = dict(base)
        for family, env_name in cls.ENV_OVERRIDES.items():
            raw = os.environ.get(env_name, "").strip()
            if not raw:
                continue
            try:
                value = int(raw)
            except ValueError:
                continue
            if value <= 0:
                continue
            window = merged.get(family, (60.0, 60))[0]
            merged[family] = (window, value)
        return merged

    def _family_for(self, path: str, method: str | None = None) -> str:
        """Classify a request into a rate-limit family.

        路径优先 (昂贵端点 / 会话资源), 其次按方法 (写操作)。
        """
        if path in _RT_PATHS or path.startswith("/api/rt"):
            return "rt"
        if path in _DATA_PATHS:
            return "data"
        if path.startswith(_CONVERSATION_PATHS_PREFIX):
            # 会话资源路径: 按写语义分类 (DELETE/POST); 读放行在 is_limited_path 处理
            return "write"
        m = (method or "GET").upper()
        if m in _WRITE_METHODS:
            return "write"
        return "default"

    def is_limited_path(self, path: str, method: str | None = None) -> bool:
        """Return True if ``path`` + ``method`` should be rate-limited.

        - 昂贵端点 (rt / data): 无论方法都限。
        - 会话资源路径: 只限写 (DELETE/POST), 读 (GET) 放行。
        - 其他写操作: 限。
        - 其他读取: 不限。
        """
        family = self._family_for(path, method)
        if family in {"rt", "data"}:
            return True
        if family == "write":
            m = (method or "GET").upper()
            if path.startswith(_CONVERSATION_PATHS_PREFIX):
                return m in _WRITE_METHODS
            return True
        return False

    def check(
        self,
        ip: str,
        path: str,
        method: str | None = None,
        now: float | None = None,
    ) -> tuple[bool, int, str]:
        """Return ``(ok, retry_after_seconds, family)``.

        The first call from an IP primes the bucket; subsequent calls
        evict expired timestamps and either accept (appending ``now``)
        or reject. The lock is held only over the deque mutation; the
        math inside ``_Bucket.allow`` is short and idempotent.
        """
        family = self._family_for(path, method)
        window, max_req = self._limits.get(family, self._limits["default"])
        now = now if now is not None else time.time()
        with self._lock:
            bucket = self._buckets[(ip, family)]
            bucket.window_seconds = window
            bucket.max_requests = max_req
            ok, retry = bucket.allow(now)
        return ok, retry, family

    def reset(self) -> None:
        """Clear all buckets. Tests use this between cases."""
        with self._lock:
            self._buckets.clear()


def client_ip_from_headers(
    request: Any = None,
    trusted_proxies: list[str] | None = None,
    fallback: str = "unknown",
) -> str:
    """Resolve a client IP, with optional XFF trust.

    Phase 0.4 修复: 之前无条件信任 ``X-Forwarded-For`` 第一跳，攻击者可以
    curl 任意加 ``X-Forwarded-For: 1.2.3.4`` 绕过限流。现在：

    * 默认空白名单 = 不读 XFF，直接返回 ``request.client.host``。
    * 只有当 ``request.client.host`` 在 ``trusted_proxies``（或
      ``ATA_TRUSTED_PROXIES`` 环境变量）白名单内时，才读 XFF 第一跳。
    * trusted_proxies 支持 IPv4 / IPv6 CIDR（逗号分隔）。

    调用方：
    * 旧调用：``client_ip_from_headers(request.headers.items())`` → 仍兼容，
      因为 ``headers.items()`` 满足 Iterable[tuple[str, str]]，但 XFF 信任
      逻辑会 fallback 到 header 列表的第一个 x-forwarded-for。建议改成
      ``client_ip_from_headers(request)``。
    * 新调用：``client_ip_from_headers(request)`` → 用 socket peer + 可信 XFF。
    """
    if request is None:
        return fallback

    # 1) 拿到 socket peer
    peer = getattr(getattr(request, "client", None), "host", None) or fallback

    # 2) 决定 trusted_proxies 白名单
    if trusted_proxies is None:
        env = os.environ.get("ATA_TRUSTED_PROXIES", "")
        trusted_proxies = [s.strip() for s in env.split(",") if s.strip()]

    # 3) 仅在 peer 是可信代理时才读 XFF
    if not trusted_proxies or not _ip_in_cidr(peer, trusted_proxies):
        return peer

    # 4) peer 是可信代理 → 读 XFF 第一跳
    headers = getattr(request, "headers", None)
    if headers is None:
        # 旧调用方式：headers 是 iterable of (key, value)
        try:
            for key, value in request:  # type: ignore[iteration-over-non-iterable]
                if isinstance(key, str) and key.lower() == "x-forwarded-for" and value:
                    return value.split(",")[0].strip() or peer
        except TypeError:
            pass
        return peer
    xff = headers.get("x-forwarded-for", "") if hasattr(headers, "get") else ""
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    return peer


def _ip_in_cidr(ip: str, cidrs: list[str] | str) -> bool:
    """检查 ``ip`` 是否在 ``cidrs`` 列表中任一 CIDR 内。

    支持 IPv4 / IPv6。无效输入返回 False（不抛异常，方便 middleware 调用）。
    """
    import ipaddress

    if isinstance(cidrs, str):
        cidrs = [cidrs]
    if not ip or not cidrs:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for cidr in cidrs:
        try:
            if addr in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    return False


# ----- Secret redaction --------------------------------------------------

# 已知的 LLM / 数据源 API key 环境变量, 打日志 / 报错时脱敏
_SECRET_ENV_VARS = (
    "DASHSCOPE_API_KEY",
    "QWEN_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENAI_API_KEY",
    "KIMI_API_KEY",
    "MOONSHOT_API_KEY",
    "GLM_API_KEY",
    "ZHIPU_API_KEY",
    "ANTHROPIC_API_KEY",
    "TUSHARE_TOKEN",
)


def safe_error_message(exc: Any, max_length: int = 1000) -> str:
    """Return an audit-safe exception string without leaking configured secrets.

    Replaces every configured API key (env) and common secret-shaped tokens
    (``sk-...`` / ``Bearer ...``) with ``<redacted-secret>`` so error reports
    and audit logs are safe to share.
    """
    if isinstance(exc, BaseException):
        text = f"{type(exc).__name__}: {exc}"
    else:
        text = str(exc or "")
    for key in _SECRET_ENV_VARS:
        secret = os.environ.get(key)
        if secret and secret in text:
            text = text.replace(secret, "<redacted-secret>")
    # sk-... / Bearer <token> / KEY=value secret shapes
    text = re.sub(r"(sk-[A-Za-z0-9_\-]{8,})", "<redacted-secret>", text)
    text = re.sub(
        r"(Authorization\s*:\s*Bearer\s+)[A-Za-z0-9._\-]{8,}",
        r"\1<redacted-secret>",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", r"\1<redacted-secret>", text)
    text = re.sub(r"([A-Z_]*API_KEY=)[^\s,]+", r"\1<redacted-secret>", text)
    if len(text) > max_length:
        text = text[: max_length - 3] + "..."
    return text
