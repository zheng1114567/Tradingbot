"""Hourly market-hotspot data debugger.

The debugger is intentionally CLI-driven instead of an always-on daemon.  Run
it from Task Scheduler, cron, or a terminal.  Each pass checks local cache
readiness first; if the requested trade date is missing locally, it refreshes
the cache and then runs a small cache-first scan with live vendor fallback.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from ..config import config
from ..core.atomic_write import atomic_write_json
from .build_cache import ensure_scan_cache
from .cache_readiness import build_local_cache_readiness
from .scanner import MarketScanner
from .trading_calendar import resolve_market_trade_date

DEFAULT_INTERVAL_SECONDS = 3600


def run_hourly_debug_once(
    trade_date: str | None = None,
    *,
    output_dir: str | Path | None = None,
    pull_on_missing: bool = True,
    require_news_cache: bool = True,
    scan_top_n: int = 8,
    live_fallback: bool = True,
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
) -> dict[str, Any]:
    """Run one hourly debug pass and persist an auditable JSON report."""
    td = resolve_market_trade_date(trade_date)
    root = Path(output_dir or config.get("results_dir"))
    before = build_local_cache_readiness(
        td,
        output_dir=root,
        require_news=require_news_cache,
    )

    refreshed = False
    refresh_error = ""
    if pull_on_missing and before.get("status") != "ready":
        try:
            ensure_scan_cache(
                td,
                output_dir=root,
                compute_signals=True,
                require_news=require_news_cache,
                refresh_news=True,
                force_news=require_news_cache,
            )
            refreshed = True
        except Exception as exc:  # pragma: no cover - defensive report path
            refresh_error = str(exc)

    after = build_local_cache_readiness(
        td,
        output_dir=root,
        require_news=require_news_cache,
    )
    scan_skipped = ""
    bundle: Any | None = None
    if after.get("status") != "ready":
        scan_skipped = "cache_not_ready_after_refresh"
        coverage = _skipped_scan_snapshot(scan_skipped, after)
    else:
        scanner = MarketScanner(
            top_sectors=8,
            top_n=scan_top_n,
            cache_only=not live_fallback,
            auto_refresh_cache=False,
            live_news_fallback=live_fallback,
        )
        try:
            bundle = scanner.scan_and_collect(
                td,
                top_n=scan_top_n,
                fetch_news_full_text=False,
                live_news=live_fallback,
            )
            coverage = _coverage_snapshot(bundle)
        except Exception as exc:  # pragma: no cover - defensive ops report path
            scan_skipped = "scan_failed"
            coverage = _skipped_scan_snapshot(scan_skipped, after, error=str(exc))
    report = {
        "schema_version": "hourly_debug.v1",
        "trade_date": td,
        "ran_at": datetime.now().isoformat(timespec="seconds"),
        "interval_seconds": interval_seconds,
        "pull_on_missing": pull_on_missing,
        "require_news_cache": require_news_cache,
        "live_fallback": live_fallback,
        "cache_policy": {
            "local_first": True,
            "pull_when_cache_not_ready": pull_on_missing,
            "news_cache_required": require_news_cache,
            "live_vendor_fallback": live_fallback,
        },
        "refreshed_cache": refreshed,
        "refresh_error": refresh_error,
        "cache_before": before,
        "cache_after": after,
        "scan": {
            "candidate_count": len(getattr(bundle, "results", []) or [])
            if bundle
            else 0,
            "ticker_data_count": len(getattr(bundle, "ticker_data", {}) or {})
            if bundle
            else 0,
            "route_attempt_count": len(getattr(bundle, "route_trace", []) or [])
            if bundle
            else 0,
            "skipped": scan_skipped,
            "coverage": coverage,
        },
        "adjustments": _adjustment_advice(before, after, coverage, refresh_error),
    }
    report["report_path"] = str(_write_hourly_debug_report(root, td, report))
    return report


def run_hourly_debug_loop(
    trade_date: str | None = None,
    *,
    output_dir: str | Path | None = None,
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
    max_runs: int | None = None,
    pull_on_missing: bool = True,
    require_news_cache: bool = True,
    scan_top_n: int = 8,
    live_fallback: bool = True,
) -> list[dict[str, Any]]:
    """Run debug passes repeatedly.  ``max_runs`` keeps tests/ops bounded."""
    reports = iter_hourly_debug_loop(
        trade_date,
        output_dir=output_dir,
        interval_seconds=interval_seconds,
        max_runs=max_runs,
        pull_on_missing=pull_on_missing,
        require_news_cache=require_news_cache,
        scan_top_n=scan_top_n,
        live_fallback=live_fallback,
    )
    if max_runs is None:
        for _ in reports:
            pass
        return []
    return list(reports)


def iter_hourly_debug_loop(
    trade_date: str | None = None,
    *,
    output_dir: str | Path | None = None,
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
    max_runs: int | None = None,
    pull_on_missing: bool = True,
    require_news_cache: bool = True,
    scan_top_n: int = 8,
    live_fallback: bool = True,
):
    """Yield one report per pass without retaining unbounded history."""
    count = 0
    while True:
        report = run_hourly_debug_once(
            trade_date,
            output_dir=output_dir,
            pull_on_missing=pull_on_missing,
            require_news_cache=require_news_cache,
            scan_top_n=scan_top_n,
            live_fallback=live_fallback,
            interval_seconds=interval_seconds,
        )
        yield report
        count += 1
        if max_runs is not None and count >= max_runs:
            return
        time.sleep(interval_seconds)


def _coverage_snapshot(bundle: Any) -> dict[str, Any]:
    if hasattr(bundle, "coverage_snapshot"):
        return bundle.coverage_snapshot()
    return {
        "route_attempt_count": len(getattr(bundle, "route_trace", []) or []),
        "items": [],
    }


def _skipped_scan_snapshot(
    reason: str,
    readiness: dict[str, Any],
    *,
    error: str = "",
) -> dict[str, Any]:
    return {
        "route_attempt_count": 0,
        "route_statuses": {},
        "route_stages": {},
        "stage_method_gaps": {},
        "cache_statuses": {},
        "items": [],
        "scan_skipped": reason,
        "error": error,
        "readiness_status": readiness.get("status", "unknown"),
        "missing_required": readiness.get("missing_required") or [],
    }


def _adjustment_advice(
    before: dict[str, Any],
    after: dict[str, Any],
    coverage: dict[str, Any],
    refresh_error: str,
) -> list[dict[str, str]]:
    advice: list[dict[str, str]] = []
    if refresh_error:
        advice.append(
            {
                "level": "err",
                "title": "自动补数失败",
                "detail": refresh_error,
            }
        )
    if before.get("status") != "ready" and after.get("status") == "ready":
        advice.append(
            {
                "level": "ok",
                "title": "已自动补齐当日缓存",
                "detail": "本地缓存缺口已通过本轮刷新修复；继续观察 route_trace 的 no_data 和 error。",
            }
        )
    if after.get("status") != "ready":
        missing = ", ".join(after.get("missing_required") or [])
        advice.append(
            {
                "level": "warn",
                "title": "当日缓存仍不完整",
                "detail": missing or "缓存就绪度仍偏弱，需检查供应商和缓存写入权限。",
            }
        )
    route_statuses = coverage.get("route_statuses") or {}
    if coverage.get("scan_skipped"):
        reason = str(coverage.get("scan_skipped"))
        detail = (
            "补数后本地缓存仍未 ready，已跳过慢扫描，避免每小时任务卡在供应商链路。"
            if reason == "cache_not_ready_after_refresh"
            else coverage.get("error") or "扫描阶段失败，已保留本轮缓存快照。"
        )
        advice.append(
            {
                "level": "warn",
                "title": "扫描阶段已跳过",
                "detail": detail,
            }
        )
    if route_statuses.get("no_data"):
        advice.append(
            {
                "level": "ok" if route_statuses.get("success") else "warn",
                "title": "本地缓存未命中已触发降级",
                "detail": (
                    f"本轮出现 {route_statuses['no_data']} 次 no_data；"
                    "扫描已继续按 local_cache → 免费在线源 的顺序拉取当日数据。"
                ),
            }
        )
    if route_statuses.get("error") or route_statuses.get("rate_limited"):
        advice.append(
            {
                "level": "warn",
                "title": "供应商链路需要调整",
                "detail": "扫描 route_trace 出现 error/rate_limited；优先检查对应供应商限流或降级顺序。",
            }
        )
    if not advice:
        advice.append(
            {
                "level": "ok",
                "title": "暂无需要调整",
                "detail": "本轮缓存、扫描和供应商降级链路均未暴露硬缺口。",
            }
        )
    return advice


def _write_hourly_debug_report(
    root: Path, trade_date: str, payload: dict[str, Any]
) -> Path:
    out_dir = root / "hourly_debug"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"hourly_debug_{trade_date}_{stamp}.json"
    atomic_write_json(path, payload)
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run hourly cache/debug checks for market-hotspot analysis."
    )
    parser.add_argument("--date", "-d", dest="trade_date", help="Trade date YYYY-MM-DD")
    parser.add_argument(
        "--output-dir", help="Results/cache root; default uses configured results_dir"
    )
    parser.add_argument(
        "--interval-seconds", type=int, default=DEFAULT_INTERVAL_SECONDS
    )
    parser.add_argument("--max-runs", type=int, help="Stop after N runs")
    parser.add_argument("--once", action="store_true", help="Run one pass and exit")
    parser.add_argument(
        "--no-pull", action="store_true", help="Do not refresh missing local cache"
    )
    parser.add_argument(
        "--no-require-news-cache",
        action="store_true",
        help="Do not treat missing same-day ticker/sector news cache as a refresh trigger",
    )
    parser.add_argument(
        "--cache-only",
        action="store_true",
        help="Disable live vendor fallback during scan",
    )
    parser.add_argument(
        "--scan-top-n", type=int, default=8, help="Top candidates to collect per pass"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    max_runs = 1 if args.once else args.max_runs
    last_report: dict[str, Any] | None = None
    for report in iter_hourly_debug_loop(
        args.trade_date,
        output_dir=args.output_dir,
        interval_seconds=args.interval_seconds,
        max_runs=max_runs,
        pull_on_missing=not args.no_pull,
        require_news_cache=not args.no_require_news_cache,
        scan_top_n=args.scan_top_n,
        live_fallback=not args.cache_only,
    ):
        last_report = report
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str), flush=True)
    if last_report is None:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
