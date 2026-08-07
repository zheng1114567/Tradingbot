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

    # 在线修复主源已切换为东财: 测试里让东财失败, 验证仍降级走 baostock.
    def fake_eastmoney(ticker, start_date, end_date):
        raise RuntimeError("eastmoney unavailable in test")

    monkeypatch.setattr(cache, "_fetch_daily_eastmoney", fake_eastmoney)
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
    assert str(rows[0]["trade_date"])[:10] == "2026-07-10"
    assert rows[0]["_cache_status"] == "vendor_fetch"


def test_get_daily_local_repairs_missing_day_by_default(monkeypatch):
    calls = []

    def fake_get_cached_daily(
        ticker, start_date=None, end_date=None, *, allow_online_repair=True
    ):
        calls.append(
            {
                "ticker": ticker,
                "start_date": start_date,
                "end_date": end_date,
                "allow_online_repair": allow_online_repair,
            }
        )
        return [
            {"code": ticker, "trade_date": end_date, "_cache_status": "vendor_fetch"}
        ]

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

    def fake_get_cached_daily(
        ticker, start_date=None, end_date=None, *, allow_online_repair=True
    ):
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


def _make_news_cache(tmp_path, ticker, dated_news):
    """Create news/<date>/<safe>.json files; return the cache dir."""
    import json

    safe = ticker.replace(".", "_")
    for trade_date, items in dated_news.items():
        d = tmp_path / "news" / trade_date
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{safe}.json").write_text(json.dumps(items), "utf-8")
    return tmp_path


def test_get_ticker_recent_news_does_not_leak_future_news(tmp_path, monkeypatch):
    from advanced_trading_agent.data_agent import local_cache as lc_mod

    future = [{"title": "未来新闻", "date": "2026-08-03"}]
    cache_dir = _make_news_cache(
        tmp_path, "000001.SZ", {"2026-07-31": [], "2026-08-03": future}
    )
    orig_cls = lc_mod.LocalCache
    monkeypatch.setattr(lc_mod, "LocalCache", lambda: orig_cls(cache_dir=cache_dir))
    result = lc_mod.get_ticker_recent_news("000001.SZ", trade_date="2026-07-31")
    assert result == []  # 不得取到 08-03 的未来新闻


def test_get_ticker_recent_news_falls_back_to_prior_days(tmp_path, monkeypatch):
    from advanced_trading_agent.data_agent import local_cache as lc_mod

    prior = [{"title": "昨日新闻", "date": "2026-07-30"}]
    cache_dir = _make_news_cache(tmp_path, "000001.SZ", {"2026-07-30": prior})
    orig_cls = lc_mod.LocalCache
    monkeypatch.setattr(lc_mod, "LocalCache", lambda: orig_cls(cache_dir=cache_dir))
    result = lc_mod.get_ticker_recent_news("000001.SZ", trade_date="2026-07-31")
    assert len(result) == 1
    assert result[0]["title"] == "昨日新闻"


def test_scale_changed_detects_overlap_conflict():
    existing = pd.DataFrame(
        {
            "code": ["000001.SZ", "000001.SZ"],
            "date": ["2026-07-09", "2026-07-10"],
            "close": [10.0, 10.2],
        }
    )
    fetched = pd.DataFrame(
        {
            "code": ["000001.SZ", "000001.SZ"],
            "date": ["2026-07-09", "2026-07-10"],
            "close": [10.8, 10.9],  # 除权后重标度
        }
    )
    assert LocalCache._scale_changed(existing, fetched) is True


def test_scale_changed_detects_boundary_jump_without_overlap():
    existing = pd.DataFrame(
        {
            "code": ["000001.SZ"],
            "date": ["2026-07-09"],
            "close": [10.0],
        }
    )
    fetched = pd.DataFrame(
        {
            "code": ["000001.SZ"],
            "date": ["2026-07-10"],
            "close": [12.5],  # >20% 边界跳变 → 重标度
        }
    )
    assert LocalCache._scale_changed(existing, fetched) is True


def test_scale_changed_false_on_consistent_series():
    existing = pd.DataFrame(
        {
            "code": ["000001.SZ"],
            "date": ["2026-07-09"],
            "close": [10.0],
        }
    )
    fetched = pd.DataFrame(
        {
            "code": ["000001.SZ"],
            "date": ["2026-07-10"],
            "close": [10.2],  # 正常日波动
        }
    )
    assert LocalCache._scale_changed(existing, fetched) is False


def test_ensure_daily_data_rebuilds_cache_on_scale_change(tmp_path, monkeypatch):
    cache = LocalCache(cache_dir=tmp_path)
    daily_dir = tmp_path / "daily"
    daily_dir.mkdir()
    old_path = daily_dir / "000001_SZ.parquet"
    # 旧缓存: 07-09 close=10.0 (旧 scale)
    pd.DataFrame(
        [
            {
                "date": "2026-07-09",
                "code": "000001.SZ",
                "close": 10.0,
                "open": 10.0,
                "high": 10.5,
                "low": 9.9,
                "volume": 1000,
                "amount": 10000000,
                "data_source": "fixture",
            },
        ]
    ).to_parquet(old_path, index=False)

    calls = []

    def fake_fetch(ticker, start_date, end_date):
        calls.append((start_date, end_date))
        if len(calls) == 1:
            # 首次: 07-10 新 scale, 且 07-09 重叠值 10.0 vs 10.8 → 冲突
            return pd.DataFrame(
                [
                    {
                        "date": "2026-07-09",
                        "code": ticker,
                        "close": 10.8,
                        "open": 10.8,
                        "high": 10.9,
                        "low": 10.7,
                        "volume": 900,
                        "amount": 9000000,
                        "data_source": "online",
                    },
                    {
                        "date": "2026-07-10",
                        "code": ticker,
                        "close": 10.9,
                        "open": 10.8,
                        "high": 11.0,
                        "low": 10.7,
                        "volume": 1100,
                        "amount": 11000000,
                        "data_source": "online",
                    },
                ]
            )
        # 重建: 从最早缓存日期全量返回当前 scale
        return pd.DataFrame(
            [
                {
                    "date": "2026-07-09",
                    "code": ticker,
                    "close": 10.8,
                    "open": 10.8,
                    "high": 10.9,
                    "low": 10.7,
                    "volume": 900,
                    "amount": 9000000,
                    "data_source": "online",
                },
                {
                    "date": "2026-07-10",
                    "code": ticker,
                    "close": 10.9,
                    "open": 10.8,
                    "high": 11.0,
                    "low": 10.7,
                    "volume": 1100,
                    "amount": 11000000,
                    "data_source": "online",
                },
            ]
        )

    # 东财不可用 → 降级 baostock (重建路径同样走 primary 降级).
    def fake_eastmoney(ticker, start_date, end_date):
        raise RuntimeError("eastmoney unavailable in test")

    monkeypatch.setattr(cache, "_fetch_daily_eastmoney", fake_eastmoney)
    monkeypatch.setattr(cache, "_fetch_daily_baostock", fake_fetch)
    rows = cache.ensure_daily_data(
        "000001.SZ", start_date="2026-07-09", end_date="2026-07-10"
    )
    assert len(calls) == 2  # 触发重建
    assert calls[1][0] == "2026-07-09"  # 重建从最早缓存日期
    close_09 = [r["close"] for r in rows if str(r["trade_date"])[:10] == "2026-07-09"]
    assert close_09 == [10.8]  # 新 scale 覆盖旧缓存值


def test_ensure_daily_data_prefers_eastmoney_fetch(tmp_path, monkeypatch):
    """在线修复主源: get_daily_eastmoney 成功 → 不再走 baostock, data_source 正确."""
    from advanced_trading_agent.data_agent import collector

    cache = LocalCache(cache_dir=tmp_path)
    eastmoney_calls = []
    baostock_calls = []

    def fake_eastmoney(code="", start_date=None, end_date=None, **kwargs):
        eastmoney_calls.append((code, start_date, end_date))
        return [
            {
                "trade_date": "2026-07-10",
                "open": 10.0,
                "close": 10.5,
                "high": 10.6,
                "low": 9.9,
                "volume": 1000,
                "amount": 12000000.0,
                "amplitude": 7.0,
                "pct_chg": 5.0,
                "change": 0.5,
                "turnover_rate": 1.2,
                "code": "000001.SZ",
                "data_source": "eastmoney",
            }
        ]

    def fake_baostock(ticker, start_date, end_date):
        baostock_calls.append((ticker, start_date, end_date))
        return pd.DataFrame()

    monkeypatch.setattr(collector, "get_daily_eastmoney", fake_eastmoney)
    monkeypatch.setattr(cache, "_fetch_daily_baostock", fake_baostock)

    rows = cache.ensure_daily_data(
        "000001.SZ", start_date="2026-07-10", end_date="2026-07-10"
    )

    assert eastmoney_calls == [("000001.SZ", "2026-07-10", "2026-07-10")]
    assert baostock_calls == []
    assert len(rows) == 1
    assert rows[0]["data_source"] == "eastmoney"
    assert rows[0]["_cache_status"] == "vendor_fetch"


def test_ensure_daily_data_falls_back_to_baostock_when_eastmoney_fails(
    tmp_path, monkeypatch
):
    """东财 kline 失败 (NoMarketDataError) → 降级 baostock, 不抛错."""
    from advanced_trading_agent.data_agent import collector

    cache = LocalCache(cache_dir=tmp_path)
    eastmoney_calls = []
    baostock_calls = []

    def fake_eastmoney(code="", start_date=None, end_date=None, **kwargs):
        eastmoney_calls.append((code, start_date, end_date))
        raise collector.NoMarketDataError(
            "eastmoney down", symbol=code, vendor="eastmoney"
        )

    def fake_baostock(ticker, start_date, end_date):
        baostock_calls.append((ticker, start_date, end_date))
        return pd.DataFrame(
            [
                {
                    "date": "2026-07-10",
                    "code": ticker,
                    "close": 10.5,
                    "amount": 1200,
                    "data_source": "baostock",
                }
            ]
        )

    monkeypatch.setattr(collector, "get_daily_eastmoney", fake_eastmoney)
    monkeypatch.setattr(cache, "_fetch_daily_baostock", fake_baostock)

    rows = cache.ensure_daily_data(
        "000001.SZ", start_date="2026-07-10", end_date="2026-07-10"
    )

    assert eastmoney_calls == [("000001.SZ", "2026-07-10", "2026-07-10")]
    assert baostock_calls == [("000001.SZ", "2026-07-10", "2026-07-10")]
    assert len(rows) == 1
    assert rows[0]["_cache_status"] == "vendor_fetch"
    assert rows[0]["data_source"] == "baostock"


def test_nearest_cache_file_never_falls_forward_to_future_date(tmp_path, monkeypatch):
    """回归: 历史日期缺精确缓存时, 回退绝不能选未来日期的文件(look-ahead)."""
    import advanced_trading_agent.data_agent.local_cache as lc

    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    (cache_dir / "dragon_tiger_2026-07-01.json").write_text(
        '[{"date": "2026-07-01"}]', "utf-8"
    )
    (cache_dir / "dragon_tiger_2026-08-05.json").write_text(
        '[{"date": "2026-08-05"}]', "utf-8"
    )
    monkeypatch.setattr(lc, "_CACHE_DIR", cache_dir)

    # 请求历史日期 07-15(无精确文件) -> 必须回退到 07-01, 不能吞 08-05 的未来数据
    path = lc._nearest_cache_file("dragon_tiger_*.json", "2026-07-15")
    assert path is not None
    assert path.name == "dragon_tiger_2026-07-01.json"

    # 精确文件存在 -> 用精确文件
    exact = lc._nearest_cache_file("dragon_tiger_*.json", "2026-08-05")
    assert exact.name == "dragon_tiger_2026-08-05.json"


def test_nearest_cache_file_skips_non_date_files(tmp_path, monkeypatch):
    """回归: risk_*.json glob 不能命中 risk_blacklist.json 这类非日期文件."""
    import advanced_trading_agent.data_agent.local_cache as lc

    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    (cache_dir / "risk_blacklist.json").write_text("[]", "utf-8")
    (cache_dir / "risk_2026-07-01.json").write_text("{}", "utf-8")
    monkeypatch.setattr(lc, "_CACHE_DIR", cache_dir)

    path = lc._nearest_cache_file("risk_*.json", "2026-07-31")
    assert path is not None
    assert path.name == "risk_2026-07-01.json"


def test_save_cached_etf_spot_merges_instead_of_overwriting(tmp_path, monkeypatch):
    """回归: 部分抓取不能冲掉先前完整快照 (对齐 news/daily 的 merge 语义)."""
    import advanced_trading_agent.data_agent.local_cache as lc

    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    monkeypatch.setattr(lc, "_CACHE_DIR", cache_dir)

    lc.save_cached_etf_spot(
        [
            {"code": "510300.SH", "name": "沪深300ETF", "amount": 100},
            {"code": "588000.SH", "name": "科创50ETF", "amount": 200},
        ],
        trade_date="2026-08-05",
    )
    # 第二次只拿到 1 只 (部分抓取) — 不应覆盖掉已有的 588000
    lc.save_cached_etf_spot(
        [{"code": "510300.SH", "name": "沪深300ETF", "amount": 150}],
        trade_date="2026-08-05",
    )
    rows = lc.get_cached_etf_spot("2026-08-05")
    codes = {r.get("code") for r in rows}
    assert codes == {"510300.SH", "588000.SH"}


def test_get_cached_market_breadth_reads_target_window(tmp_path, monkeypatch):
    """回归: market breadth 按最近窗口读 parquet, 目标日计数正确."""
    import pandas as pd

    import advanced_trading_agent.data_agent.local_cache as lc

    cache_dir = tmp_path / "local_cache"
    daily_dir = cache_dir / "daily"
    daily_dir.mkdir(parents=True)
    monkeypatch.setattr(lc, "_CACHE_DIR", cache_dir)

    def write(code, rows):
        pd.DataFrame(rows).to_parquet(daily_dir / f"{code}.parquet", index=False)

    # A 涨 (+10%), B 跌 (-10%); 各带 07-09 前收 + 06-01 旧行 (验证 window 过滤)
    write(
        "000001_SZ",
        [
            {"datetime": "2026-06-01 15:00", "close": 5.0, "code": "000001.SZ"},
            {"datetime": "2026-07-09 15:00", "close": 10.0, "code": "000001.SZ"},
            {"datetime": "2026-07-10 15:00", "close": 11.0, "code": "000001.SZ"},
        ],
    )
    write(
        "000002_SZ",
        [
            {"datetime": "2026-06-01 15:00", "close": 5.0, "code": "000002.SZ"},
            {"datetime": "2026-07-09 15:00", "close": 10.0, "code": "000002.SZ"},
            {"datetime": "2026-07-10 15:00", "close": 9.0, "code": "000002.SZ"},
        ],
    )

    result = lc.get_cached_market_breadth("2026-07-10")
    assert result["advance_count"] == 1  # A
    assert result["decline_count"] == 1  # B
    assert result["sample_size"] == 2
    assert result["matched_rows"] == 2
