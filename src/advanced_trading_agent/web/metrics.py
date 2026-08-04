"""In-process Prometheus-style metrics registry.

Lightweight counter / histogram registry with no external dependency on
``prometheus_client``. Emits the Prometheus text exposition format
(``text/plain; version=0.0.4``) directly so it works in any deployment
without a sidecar.

Scope
-----
* **Process-local only.** Single-process counters; not cluster-aware.
  Acceptable for a research console that runs as a single uvicorn
  worker behind loopback.
* **Counters + histogram buckets only.** No gauges other than
  ``process_start_time_seconds``. Sufficient for K8s liveness scraping.

Used by
-------
* :mod:`web.console` — populates HTTP / rate-limit / request counters
  from the request middleware and renders the metrics endpoint.
* :mod:`llm.client` — increments ``llm_calls_total`` on every chat
  call (success / failure).
* :mod:`risk.hard_risk` — increments ``risk_veto_total`` whenever
  :meth:`HardRiskController.check_all` produces a non-PASS verdict.
"""

from __future__ import annotations

import threading
import time
from typing import Mapping


# Histogram buckets (seconds). Matches the standard Prometheus default
# histogram buckets so existing dashboard templates work without remap.
_HIST_BUCKETS: tuple[float, ...] = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)


def _escape_label(value: str) -> str:
    """Escape a label value per Prometheus exposition format rules."""
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class MetricsRegistry:
    """Thread-safe in-memory counter / histogram registry.

    All mutators acquire :attr:`_lock` before touching the internal
    dicts. The render path also takes the lock so a concurrent
    ``inc_*`` call cannot interleave a half-built metric line.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._process_start_time: float = time.time()
        # http_requests_total{path, status}
        self._http_requests: dict[tuple[str, str], int] = {}
        # http_request_duration_seconds histogram
        self._duration_buckets: dict[tuple[str, str], int] = {}
        self._duration_sum: dict[str, float] = {}
        self._duration_count: dict[str, int] = {}
        # llm_calls_total{provider, status}
        self._llm_calls: dict[tuple[str, str], int] = {}
        # llm_tokens_total{provider, type} (type: input|output)
        self._llm_tokens: dict[tuple[str, str], int] = {}
        # risk_veto_total{layer, type}
        self._risk_veto: dict[tuple[str, str], int] = {}
        # rate_limit_drops_total{endpoint}
        self._rate_limit_drops: dict[str, int] = {}

    # ------------------------------------------------------------------
    # Mutators
    # ------------------------------------------------------------------
    def inc_http_request(self, path: str, status: int) -> None:
        """Record one served HTTP request."""
        key = (str(path), str(int(status)))
        with self._lock:
            self._http_requests[key] = self._http_requests.get(key, 0) + 1

    def observe_http_duration(self, path: str, seconds: float) -> None:
        """Record one HTTP request latency observation."""
        path = str(path)
        with self._lock:
            for le in _HIST_BUCKETS:
                le_str = str(le)
                if seconds <= le:
                    bkey = (path, le_str)
                    self._duration_buckets[bkey] = (
                        self._duration_buckets.get(bkey, 0) + 1
                    )
            inf_key = (path, "+Inf")
            self._duration_buckets[inf_key] = self._duration_buckets.get(inf_key, 0) + 1
            self._duration_sum[path] = self._duration_sum.get(path, 0.0) + float(
                seconds
            )
            self._duration_count[path] = self._duration_count.get(path, 0) + 1

    def inc_llm_call(self, provider: str, status: str) -> None:
        """Record one LLM call outcome. ``status`` is ``ok`` or ``error``."""
        key = (str(provider), str(status))
        with self._lock:
            self._llm_calls[key] = self._llm_calls.get(key, 0) + 1

    def inc_llm_tokens(
        self, provider: str, input_tokens: int, output_tokens: int
    ) -> None:
        """Record token usage for one LLM call."""
        provider = str(provider)
        with self._lock:
            for ttype, count in (("input", input_tokens), ("output", output_tokens)):
                if count > 0:
                    key = (provider, ttype)
                    self._llm_tokens[key] = self._llm_tokens.get(key, 0) + int(count)

    def inc_risk_veto(self, layer: str, vtype: str) -> None:
        """Record one risk veto. ``layer`` is ``hard``/``soft``; ``vtype`` is
        the :class:`RiskVerdictType` value (``HARD_VETO`` / ``SOFT_VETO``)."""
        key = (str(layer), str(vtype))
        with self._lock:
            self._risk_veto[key] = self._risk_veto.get(key, 0) + 1

    def inc_rate_limit_drop(self, endpoint: str) -> None:
        """Record one request rejected by the per-IP rate limiter."""
        endpoint = str(endpoint)
        with self._lock:
            self._rate_limit_drops[endpoint] = (
                self._rate_limit_drops.get(endpoint, 0) + 1
            )

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def render_prometheus(self) -> str:
        """Render all metrics in Prometheus text exposition format (0.0.4)."""
        lines: list[str] = []
        with self._lock:
            # process_start_time_seconds (gauge)
            lines.append(
                "# HELP process_start_time_seconds Process start time (Unix epoch)."
            )
            lines.append("# TYPE process_start_time_seconds gauge")
            lines.append(f"process_start_time_seconds {self._process_start_time:.3f}")
            lines.append("")

            # http_requests_total
            lines.append("# HELP http_requests_total Total HTTP requests served.")
            lines.append("# TYPE http_requests_total counter")
            for (path, status), value in sorted(self._http_requests.items()):
                lines.append(
                    f'http_requests_total{{path="{_escape_label(path)}",'
                    f'status="{status}"}} {value}'
                )
            lines.append("")

            # http_request_duration_seconds (histogram)
            lines.append(
                "# HELP http_request_duration_seconds HTTP request latency in seconds."
            )
            lines.append("# TYPE http_request_duration_seconds histogram")
            for (path, le), value in sorted(self._duration_buckets.items()):
                lines.append(
                    f"http_request_duration_seconds_bucket{{"
                    f'path="{_escape_label(path)}",le="{le}"}} {value}'
                )
            for path, total in sorted(self._duration_sum.items()):
                lines.append(
                    f"http_request_duration_seconds_sum{{"
                    f'path="{_escape_label(path)}"}} {total:.6f}'
                )
            for path, count in sorted(self._duration_count.items()):
                lines.append(
                    f"http_request_duration_seconds_count{{"
                    f'path="{_escape_label(path)}"}} {count}'
                )
            lines.append("")

            # llm_calls_total
            lines.append("# HELP llm_calls_total Total LLM API calls.")
            lines.append("# TYPE llm_calls_total counter")
            for (provider, status), value in sorted(self._llm_calls.items()):
                lines.append(
                    f'llm_calls_total{{provider="{_escape_label(provider)}",'
                    f'status="{_escape_label(status)}"}} {value}'
                )
            lines.append("")

            # llm_tokens_total
            lines.append("# HELP llm_tokens_total Total LLM tokens consumed.")
            lines.append("# TYPE llm_tokens_total counter")
            for (provider, ttype), value in sorted(self._llm_tokens.items()):
                lines.append(
                    f'llm_tokens_total{{provider="{_escape_label(provider)}",'
                    f'type="{_escape_label(ttype)}"}} {value}'
                )
            lines.append("")

            # risk_veto_total
            lines.append("# HELP risk_veto_total Total risk veto decisions.")
            lines.append("# TYPE risk_veto_total counter")
            for (layer, vtype), value in sorted(self._risk_veto.items()):
                lines.append(
                    f'risk_veto_total{{layer="{_escape_label(layer)}",'
                    f'type="{_escape_label(vtype)}"}} {value}'
                )
            lines.append("")

            # rate_limit_drops_total
            lines.append(
                "# HELP rate_limit_drops_total Requests rejected by per-IP rate limit."
            )
            lines.append("# TYPE rate_limit_drops_total counter")
            for endpoint, value in sorted(self._rate_limit_drops.items()):
                lines.append(
                    f'rate_limit_drops_total{{endpoint="{_escape_label(endpoint)}"}} {value}'
                )
            lines.append("")

        return "\n".join(lines)

    def snapshot(self) -> Mapping[str, Mapping[tuple[str, ...], int]]:
        """Return a point-in-time copy of all counters.

        Used by tests; the production render path uses
        :meth:`render_prometheus` instead.
        """
        with self._lock:
            return {
                "http_requests_total": {k: v for k, v in self._http_requests.items()},
                "http_request_duration_seconds_bucket": {
                    k: v for k, v in self._duration_buckets.items()
                },
                "http_request_duration_seconds_sum": {
                    ("path",): v for v in self._duration_sum.values()
                },
                "http_request_duration_seconds_count": {
                    ("path",): v for v in self._duration_count.values()
                },
                "llm_calls_total": {k: v for k, v in self._llm_calls.items()},
                "llm_tokens_total": {k: v for k, v in self._llm_tokens.items()},
                "risk_veto_total": {k: v for k, v in self._risk_veto.items()},
                "rate_limit_drops_total": {
                    k: v for k, v in self._rate_limit_drops.items()
                },
            }

    def reset(self) -> None:
        """Clear all counters. Used by tests to start from a known state."""
        with self._lock:
            self._http_requests.clear()
            self._duration_buckets.clear()
            self._duration_sum.clear()
            self._duration_count.clear()
            self._llm_calls.clear()
            self._llm_tokens.clear()
            self._risk_veto.clear()
            self._rate_limit_drops.clear()


# Module-level singleton — shared across the web app and other modules.
# Importers should use ``from .metrics import METRICS`` rather than
# instantiating their own registry.
METRICS = MetricsRegistry()
