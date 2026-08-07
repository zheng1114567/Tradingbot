from __future__ import annotations

import json
from pathlib import Path

from advanced_trading_agent.data_agent import hourly_debug
from advanced_trading_agent.data_agent.scanner import ScanResult


class FakeBundle:
    results = [ScanResult("300750.SZ", "宁德时代", "hot_sector", "新能源", 8.0, "test")]
    ticker_data = {
        "300750.SZ": {"daily": [{"close": 1}], "capital_flow": [], "news": []}
    }
    route_trace = [
        {"method": "get_sector", "vendor": "local_cache", "status": "no_data"},
        {"method": "get_sector", "vendor": "akshare", "status": "success"},
    ]

    def coverage_snapshot(self):
        return {
            "route_attempt_count": len(self.route_trace),
            "route_statuses": {"no_data": 1, "success": 1},
            "items": [{"name": "热点板块", "status": "ok", "count": 1}],
        }


def test_hourly_debug_once_refreshes_missing_cache_and_uses_live_fallback(
    monkeypatch, tmp_path
):
    readiness_calls = []
    refresh_calls = []
    scanner_calls = []

    def fake_readiness(trade_date, *, output_dir=None, **kwargs):
        readiness_calls.append({"trade_date": trade_date, "output_dir": output_dir})
        if len(readiness_calls) == 1:
            return {
                "trade_date": trade_date,
                "status": "missing_required",
                "score": 25,
                "missing_required": ["sector_ranking"],
                "items": [],
                "remediation": [],
            }
        return {
            "trade_date": trade_date,
            "status": "ready",
            "score": 100,
            "missing_required": [],
            "items": [],
            "remediation": [],
        }

    def fake_ensure_scan_cache(trade_date, **kwargs):
        refresh_calls.append({"trade_date": trade_date, **kwargs})
        return Path(kwargs["output_dir"]) / "local_cache"

    class FakeScanner:
        def __init__(self, **kwargs):
            scanner_calls.append(kwargs)

        def scan_and_collect(self, trade_date, **kwargs):
            scanner_calls.append({"scan_trade_date": trade_date, **kwargs})
            return FakeBundle()

    monkeypatch.setattr(hourly_debug, "build_local_cache_readiness", fake_readiness)
    monkeypatch.setattr(hourly_debug, "ensure_scan_cache", fake_ensure_scan_cache)
    monkeypatch.setattr(hourly_debug, "MarketScanner", FakeScanner)

    payload = hourly_debug.run_hourly_debug_once(
        "2026-07-15",
        output_dir=tmp_path,
        scan_top_n=3,
    )

    assert payload["trade_date"] == "2026-07-15"
    assert payload["refreshed_cache"] is True
    assert refresh_calls == [
        {
            "trade_date": "2026-07-15",
            "output_dir": tmp_path,
            "compute_signals": True,
            "require_news": True,
            "refresh_news": True,
            "force_news": True,
        }
    ]
    assert scanner_calls[0]["cache_only"] is False
    assert scanner_calls[0]["live_news_fallback"] is True
    assert scanner_calls[1]["scan_trade_date"] == "2026-07-15"
    assert scanner_calls[1]["top_n"] == 3
    assert scanner_calls[1]["live_news"] is True
    assert payload["scan"]["coverage"]["route_statuses"]["success"] == 1
    assert payload["adjustments"][0]["title"] == "已自动补齐当日缓存"
    report_path = Path(payload["report_path"])
    assert report_path.exists()
    assert (
        json.loads(report_path.read_text("utf-8"))["schema_version"]
        == "hourly_debug.v1"
    )


def test_hourly_debug_requires_news_cache_and_forces_news_when_only_attempted(
    monkeypatch, tmp_path
):
    readiness_calls = []
    refresh_calls = []

    def fake_readiness(trade_date, *, output_dir=None, require_news=False, **kwargs):
        readiness_calls.append(
            {
                "trade_date": trade_date,
                "output_dir": output_dir,
                "require_news": require_news,
            }
        )
        return {
            "trade_date": trade_date,
            "status": "degraded",
            "score": 85,
            "missing_required": [],
            "items": [
                {
                    "id": "news",
                    "label": "个股新闻缓存",
                    "status": "warn",
                    "required": True,
                    "detail": "已尝试缓存，但未落地新闻文件",
                }
            ],
            "remediation": [],
        }

    def fake_ensure_scan_cache(trade_date, **kwargs):
        refresh_calls.append({"trade_date": trade_date, **kwargs})
        return Path(kwargs["output_dir"]) / "local_cache"

    class FakeScanner:
        def __init__(self, **kwargs):
            pass

        def scan_and_collect(self, trade_date, **kwargs):
            return FakeBundle()

    monkeypatch.setattr(hourly_debug, "build_local_cache_readiness", fake_readiness)
    monkeypatch.setattr(hourly_debug, "ensure_scan_cache", fake_ensure_scan_cache)
    monkeypatch.setattr(hourly_debug, "MarketScanner", FakeScanner)

    payload = hourly_debug.run_hourly_debug_once(
        "2026-07-15",
        output_dir=tmp_path,
    )

    assert [call["require_news"] for call in readiness_calls] == [True, True]
    assert refresh_calls[0]["require_news"] is True
    assert refresh_calls[0]["refresh_news"] is True
    assert refresh_calls[0]["force_news"] is True
    assert payload["require_news_cache"] is True
    assert payload["scan"]["skipped"] == "cache_not_ready_after_refresh"
    assert any(item["title"] == "扫描阶段已跳过" for item in payload["adjustments"])


def test_hourly_debug_reports_local_cache_miss_fallback_without_refresh(
    monkeypatch, tmp_path
):
    refresh_calls = []

    def fake_readiness(trade_date, *, output_dir=None, **kwargs):
        return {
            "trade_date": trade_date,
            "status": "ready",
            "score": 100,
            "missing_required": [],
            "items": [],
            "remediation": [],
        }

    class FakeScanner:
        def __init__(self, **kwargs):
            pass

        def scan_and_collect(self, trade_date, **kwargs):
            return FakeBundle()

    monkeypatch.setattr(hourly_debug, "build_local_cache_readiness", fake_readiness)
    monkeypatch.setattr(
        hourly_debug,
        "ensure_scan_cache",
        lambda *args, **kwargs: refresh_calls.append((args, kwargs)),
    )
    monkeypatch.setattr(hourly_debug, "MarketScanner", FakeScanner)

    payload = hourly_debug.run_hourly_debug_once(
        "2026-07-15",
        output_dir=tmp_path,
    )

    assert payload["refreshed_cache"] is False
    assert refresh_calls == []
    assert any(
        item["title"] == "本地缓存未命中已触发降级" for item in payload["adjustments"]
    )


def test_hourly_debug_loop_can_run_bounded_without_sleep(monkeypatch, tmp_path):
    runs = []
    sleep_calls = []

    def fake_once(trade_date, **kwargs):
        runs.append({"trade_date": trade_date, **kwargs})
        return {"trade_date": trade_date, "report_path": str(tmp_path / "x.json")}

    monkeypatch.setattr(hourly_debug, "run_hourly_debug_once", fake_once)
    monkeypatch.setattr(
        hourly_debug.time, "sleep", lambda seconds: sleep_calls.append(seconds)
    )

    payloads = hourly_debug.run_hourly_debug_loop(
        "2026-07-15",
        output_dir=tmp_path,
        interval_seconds=1,
        max_runs=2,
        scan_top_n=2,
    )

    assert len(payloads) == 2
    assert len(runs) == 2
    assert sleep_calls == [1]


def test_hourly_debug_main_prints_each_loop_run(monkeypatch, capsys, tmp_path):
    calls = []
    sleep_calls = []

    def fake_once(trade_date, **kwargs):
        calls.append({"trade_date": trade_date, **kwargs})
        return {
            "schema_version": "hourly_debug.v1",
            "trade_date": trade_date,
            "interval_seconds": kwargs["interval_seconds"],
            "report_path": str(tmp_path / f"run_{len(calls)}.json"),
        }

    monkeypatch.setattr(hourly_debug, "run_hourly_debug_once", fake_once)
    monkeypatch.setattr(
        hourly_debug.time, "sleep", lambda seconds: sleep_calls.append(seconds)
    )

    exit_code = hourly_debug.main(
        [
            "--date",
            "2026-07-15",
            "--output-dir",
            str(tmp_path),
            "--interval-seconds",
            "1",
            "--max-runs",
            "2",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert len(calls) == 2
    assert sleep_calls == [1]
    assert output.count('"schema_version": "hourly_debug.v1"') == 2
    assert '"interval_seconds": 1' in output
