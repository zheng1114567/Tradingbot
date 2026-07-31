"""Web console security helpers — auth verification + per-IP rate limit.

Extracted from ``web.console`` to keep that file focused on streaming and
routing. The helpers here are deliberately dependency-free (no FastAPI
imports) so they can be unit-tested without spinning up an app.

Design notes
------------
* Token verification is permissive in dev: when ``ATA_WEB_AUTH_TOKEN`` is
  unset, all requests pass through. The README warns that production
  deployments MUST set the token; we surface a warning at startup.
* Rate limiting uses a per-IP fixed-window counter, not a true sliding
  window. It is intentionally lightweight (in-memory ``dict``) — for a
  real multi-replica deployment swap in Redis. The limit applies to the
  expensive endpoints only (``/api/rt`` and ``/api/rt/audit``) so cheap
  reads stay uncapped.
* Every rejection emits a structured error so the front-end can render a
  useful message rather than a bare 429/401.
"""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any


# ----- Auth token verification --------------------------------------------


def is_auth_required() -> bool:
    """Return True when an ``ATA_WEB_AUTH_TOKEN`` is configured."""
    return bool(os.environ.get("ATA_WEB_AUTH_TOKEN", "").strip())


def extract_bearer_token(authorization_header: str | None) -> str:
    """Pull the token out of an ``Authorization: Bearer <token>`` header.

    Returns an empty string when the header is missing, malformed, or
    does not start with the ``Bearer`` scheme. We intentionally accept
    case-insensitive scheme names (RFC 7235) but not query-string tokens
    — those leak into access logs.
    """
    if not authorization_header:
        return ""
    parts = authorization_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1].strip()


def verify_auth_token(authorization_header: str | None) -> tuple[bool, str]:
    """Verify the inbound token against the configured env var.

    Returns ``(ok, reason)`` where ``reason`` is one of:
    ``"auth_disabled"`` (no token configured → pass), ``"ok"``,
    ``"missing"``, ``"invalid"``.
    """
    configured = os.environ.get("ATA_WEB_AUTH_TOKEN", "").strip()
    if not configured:
        # Dev mode: token is optional. README documents the production
        # requirement; the console emits a startup warning already.
        return True, "auth_disabled"
    provided = extract_bearer_token(authorization_header)
    if not provided:
        return False, "missing"
    if provided != configured:
        return False, "invalid"
    return True, "ok"


# ----- Per-IP rate limit --------------------------------------------------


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

    * ``/api/rt`` and ``/api/rt/audit``: 6 calls / minute / IP
    * everything else: 60 calls / minute / IP (still per-IP, just
      generous — these endpoints are read-mostly)
    """

    DEFAULT_LIMITS: dict[str, tuple[float, int]] = {
        # (window_seconds, max_requests)
        "rt": (60.0, 6),
        "default": (60.0, 60),
    }

    def __init__(self, limits: dict[str, tuple[float, int]] | None = None) -> None:
        self._limits = dict(limits or self.DEFAULT_LIMITS)
        self._buckets: dict[tuple[str, str], _Bucket] = defaultdict(
            lambda: _Bucket(window_seconds=60.0, max_requests=60)
        )
        self._lock = threading.Lock()

    def _family_for(self, path: str) -> str:
        if path.startswith("/api/rt"):
            return "rt"
        return "default"

    def check(
        self, ip: str, path: str, now: float | None = None
    ) -> tuple[bool, int, str]:
        """Return ``(ok, retry_after_seconds, family)``.

        The first call from an IP primes the bucket; subsequent calls
        evict expired timestamps and either accept (appending ``now``)
        or reject. The lock is held only over the deque mutation; the
        math inside ``_Bucket.allow`` is short and idempotent.
        """
        family = self._family_for(path)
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
