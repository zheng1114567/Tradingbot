from __future__ import annotations

import pandas as pd

from advanced_trading_agent.data_agent import collector
from advanced_trading_agent.data_agent.local_cache import LocalCache


def test_ensure_daily_data_repairs_missing_trade_date(tmp_path, monkeypatch):
    cache = LocalCache(cache_dir=tmp_path)
    daily_dir = tmp_path / "daily"
    daily_dir.mkdir()
    old_path = daily_dir / "000001_SZ.parquet"
    pd.DataFrame(
        [
            {
                "date": "2026-07-09",
                "code": "000001.SZ",
                "close": 10.0,
                "amount": 1000,
                "data_source": "fixture",
            }
        ]
    ).to_parquet(old_path, index=False)
    fetch_calls = []

    def fake_fetch(ticker, start_date, end_date):
        fetch_calls.append(
            {"ticker": ticker, "start_date": start_date, "end_date": end_date}
        )
        return pd.DataFrame(
            [
                {
                    "date": "2026-07-10",
                    "code": ticker,
                    "close": 10.5,
                    "amount": 1200,
                    "data_source": "online_fixture",
                }
            ]
        )

    monkeypatch.setattr(cache, "_fetch_daily_baostock", fake_fetch)

    rows = cache.ensure_daily_data(
        "000001.SZ", start_date="2026-07-10", end_date="2026-07-10"
    )

    assert fetch_calls == [
        {
            "ticker": "000001.SZ",
            "start_date": "2026-07-10",
            "end_date": "2026-07-10",
        }
    ]
    assert len(rows) == 1
    assert str(rows[0]["date"])[:10] == "2026-07-10"
    assert rows[0]["_cache_status"] == "vendor_fetch"


def test_get_daily_local_repairs_missing_day_by_default(monkeypatch):
    calls = []

    def fake_get_cached_daily(ticker, start_date=None, end_date=None, *, allow_online_repair=True):
        calls.append(
            {
                "ticker": ticker,
                "start_date": start_date,
                "end_date": end_date,
                "allow_online_repair": allow_online_repair,
            }
        )
        return [{"code": ticker, "trade_date": end_date, "_cache_status": "vendor_fetch"}]

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_daily",
        fake_get_cached_daily,
    )

    rows = collector.get_daily_local(
        "000001.SZ",
        start_date="2026-07-15",
        end_date="2026-07-15",
    )

    assert calls == [
        {
            "ticker": "000001.SZ",
            "start_date": "2026-07-15",
            "end_date": "2026-07-15",
            "allow_online_repair": True,
        }
    ]
    assert rows[0]["_cache_status"] == "vendor_fetch"


def test_get_daily_local_can_disable_online_repair(monkeypatch):
    calls = []

    def fake_get_cached_daily(ticker, start_date=None, end_date=None, *, allow_online_repair=True):
        calls.append(allow_online_repair)
        return [{"code": ticker, "trade_date": end_date, "_cache_status": "cache_only"}]

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_daily",
        fake_get_cached_daily,
    )

    collector.get_daily_local(
        "000001.SZ",
        start_date="2026-07-15",
        end_date="2026-07-15",
        allow_online_repair=False,
    )

    assert calls == [False]
