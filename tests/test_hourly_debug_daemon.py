from __future__ import annotations

import argparse
import sys

from scripts.hourly_debug_daemon import build_hourly_debug_command


def test_hourly_debug_daemon_defaults_to_hourly_loop():
    args = argparse.Namespace(
        interval_seconds=3600,
        scan_top_n=8,
        trade_date=None,
        output_dir=None,
        no_pull=False,
        cache_only=False,
        no_require_news_cache=False,
    )

    command = build_hourly_debug_command(args)

    assert command[:3] == [
        sys.executable,
        "-m",
        "advanced_trading_agent.data_agent.hourly_debug",
    ]
    assert command[command.index("--interval-seconds") + 1] == "3600"
    assert "--date" not in command
    assert "--no-pull" not in command
    assert "--cache-only" not in command


def test_hourly_debug_daemon_passes_cost_safe_flags():
    args = argparse.Namespace(
        interval_seconds=60,
        scan_top_n=2,
        trade_date="2026-07-15",
        output_dir="out",
        no_pull=True,
        cache_only=True,
        no_require_news_cache=True,
    )

    command = build_hourly_debug_command(args)

    assert command[command.index("--interval-seconds") + 1] == "60"
    assert command[command.index("--scan-top-n") + 1] == "2"
    assert command[command.index("--date") + 1] == "2026-07-15"
    assert command[command.index("--output-dir") + 1] == "out"
    assert "--no-pull" in command
    assert "--cache-only" in command
    assert "--no-require-news-cache" in command
