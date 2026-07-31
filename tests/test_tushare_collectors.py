"""Tests for explicit Tushare Pro data adapters.

Network is fully mocked — these tests do not require a live TUSHARE_TOKEN.
"""

from __future__ import annotations

import pandas as pd
import pytest

from advanced_trading_agent.data_agent import collector
from advanced_trading_agent.data_agent.vendor_router import (
    NoMarketDataError,
    VendorNotConfiguredError,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_tushare_singleton():
    """Drop the cached pro_api instance so each test gets a fresh mock."""
    collector._TUSHARE_PRO_SINGLETON = None
    yield
    collector._TUSHARE_PRO_SINGLETON = None


class FakeTusharePro:
    """A fake Tushare pro_api exposing daily / adj_factor / fund_* / fina_indicator."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def daily(self, **kwargs):
        self.calls.append(("daily", kwargs))
        return pd.DataFrame(
            [
                {
                    "ts_code": "000001.SZ",
                    "trade_date": "20260709",  # older day
                    "open": "10.0",
                    "high": "10.8",
                    "low": "9.9",
                    "close": "10.5",
                    "pre_close": "10.0",
                    "change": "0.5",
                    "pct_chg": "5.0",
                    "vol": "10",
                    "amount": "10500",
                },
                {
                    "ts_code": "000001.SZ",
                    "trade_date": "20260710",  # latest day
                    "open": "10.0",
                    "high": "10.8",
                    "low": "9.9",
                    "close": "10.5",
                    "pre_close": "10.0",
                    "change": "0.5",
                    "pct_chg": "5.0",
                    "vol": "10",
                    "amount": "10500",
                },
            ]
        )

    def adj_factor(self, **kwargs):
        self.calls.append(("adj_factor", kwargs))
        return pd.DataFrame(
            [
                {
                    "ts_code": "000001.SZ",
                    "trade_date": "20260709",
                    "adj_factor": "1.0",
                },
                {
                    "ts_code": "000001.SZ",
                    "trade_date": "20260710",
                    "adj_factor": "2.0",
                },
            ]
        )

    def fund_basic(self, **kwargs):
        self.calls.append(("fund_basic", kwargs))
        return pd.DataFrame(
            [
                {
                    "ts_code": "512480.SH",
                    "name": "半导体ETF",
                    "management": "国泰基金",
                    "custodian": "招商银行",
                    "fund_type": "股票型",
                    "invest_type": "被动指数型",
                }
            ]
        )

    def fund_daily(self, **kwargs):
        self.calls.append(("fund_daily", kwargs))
        return pd.DataFrame(
            [
                {
                    "ts_code": "512480.SH",
                    "trade_date": "20260710",
                    "open": "1.0",
                    "high": "1.08",
                    "low": "0.99",
                    "close": "1.05",
                    "pre_close": "1.00",
                    "change": "0.05",
                    "pct_chg": "5.0",
                    "vol": "100000",
                    "amount": "105000000",
                }
            ]
        )

    def fina_indicator(self, **kwargs):
        self.calls.append(("fina_indicator", kwargs))
        return pd.DataFrame(
            [
                {
                    "ts_code": "000001.SZ",
                    "ann_date": "20260430",
                    "end_date": "20260331",
                    "eps": "1.20",
                    "bvps": "15.5",
                    "roe": "12.3",
                    "grossprofit_margin": "45.0",
                }
            ]
        )


class _FakeTushareModule:
    """Stand-in for the ``tushare`` module — only ``pro_api(token)`` is needed."""

    def __init__(self, pro: FakeTusharePro) -> None:
        self._pro = pro

    def pro_api(self, token: str) -> FakeTusharePro:  # noqa: ARG002
        return self._pro


def _patch_tushare_module(monkeypatch, pro: FakeTusharePro) -> None:
    """Wire ``_get_tushare`` to return a module that hands out the given pro instance."""
    monkeypatch.setattr(collector, "_get_tushare", lambda: _FakeTushareModule(pro))


@pytest.fixture
def fake_tushare_pro():
    return FakeTusharePro()


# ---------------------------------------------------------------------------
# _get_tushare / _tushare_pro / _tushare_ts_code
# ---------------------------------------------------------------------------


def test_get_tushare_raises_vendor_not_configured_when_missing(monkeypatch):
    """Without tushare installed, _get_tushare should raise VendorNotConfiguredError."""
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "tushare":
            raise ImportError("simulated missing tushare")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(VendorNotConfiguredError):
        collector._get_tushare()


def test_tushare_pro_raises_when_token_missing(monkeypatch):
    """Without TUSHARE_TOKEN, _tushare_pro should raise VendorNotConfiguredError."""
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)
    with pytest.raises(VendorNotConfiguredError):
        collector._tushare_pro()


def test_tushare_pro_returns_singleton(monkeypatch, fake_tushare_pro):
    monkeypatch.setenv("TUSHARE_TOKEN", "fake-token-for-test")
    _patch_tushare_module(monkeypatch, fake_tushare_pro)
    p1 = collector._tushare_pro()
    p2 = collector._tushare_pro()
    assert p1 is p2 is fake_tushare_pro


def test_tushare_ts_code_normalizes_project_format():
    assert collector._tushare_ts_code("000001.SZ") == "000001.SZ"
    assert collector._tushare_ts_code("600000") == "600000.SH"
    assert collector._tushare_ts_code("sh600000") == "600000.SH"
    assert collector._tushare_ts_code("300750.SZ") == "300750.SZ"


# ---------------------------------------------------------------------------
# _normalize_tushare_daily_frame
# ---------------------------------------------------------------------------


def test_normalize_tushare_daily_frame_applies_qfq_and_converts_vol():
    """qfq=True should divide OHLC by latest adj_factor; vol (手) → volume (shares).

    With two days, the older day gets adjusted: close_old * adj_old / adj_latest.
    """
    df = pd.DataFrame(
        [
            {
                "ts_code": "000001.SZ",
                "trade_date": "20260709",  # older day — factor 1.0
                "open": "10.0",
                "high": "10.8",
                "low": "9.9",
                "close": "10.5",
                "vol": "10",
                "amount": "10500",
            },
            {
                "ts_code": "000001.SZ",
                "trade_date": "20260710",  # latest day — factor 2.0
                "open": "10.0",
                "high": "10.8",
                "low": "9.9",
                "close": "10.5",
                "vol": "10",
                "amount": "10500",
            },
        ]
    )
    af = pd.DataFrame(
        [
            {"trade_date": "20260709", "adj_factor": "1.0"},
            {"trade_date": "20260710", "adj_factor": "2.0"},
        ]
    )
    records = collector._normalize_tushare_daily_frame(
        df, "000001.SZ", "tushare", qfq=True, adj_factor_df=af
    )
    by_date = {r["trade_date"].strftime("%Y%m%d"): r for r in records}
    # Latest day: factor ratio = 1.0 → close unchanged
    assert by_date["20260710"]["close"] == pytest.approx(10.5)
    # Older day: factor 1.0 / latest 2.0 = 0.5 → close = 5.25
    assert by_date["20260709"]["close"] == pytest.approx(5.25)
    # 10 手 → 1000 股 (volume conversion is independent of qfq)
    for r in records:
        assert r["volume"] == 1000
        assert r["data_source"] == "tushare"
        assert r["code"] == "000001.SZ"


def test_normalize_tushare_daily_frame_without_qfq_keeps_raw_close():
    """qfq=False (used for ETF) should leave OHLC untouched."""
    df = pd.DataFrame(
        [
            {
                "ts_code": "512480.SH",
                "trade_date": "20260710",
                "open": "1.0",
                "high": "1.08",
                "low": "0.99",
                "close": "1.05",
                "vol": "100",
            }
        ]
    )
    records = collector._normalize_tushare_daily_frame(
        df, "512480.SH", "tushare", qfq=False
    )
    assert records[0]["close"] == pytest.approx(1.05)
    assert "adj_factor" not in records[0]
    assert records[0]["volume"] == 10_000  # 100 手 × 100


# ---------------------------------------------------------------------------
# get_daily_tushare
# ---------------------------------------------------------------------------


def test_get_daily_tushare_returns_qfq_normalized_records(
    monkeypatch, fake_tushare_pro
):
    monkeypatch.setenv("TUSHARE_TOKEN", "fake-token-for-test")
    _patch_tushare_module(monkeypatch, fake_tushare_pro)
    monkeypatch.setattr(collector, "_vendor_jitter", lambda *a, **k: None)
    monkeypatch.setattr(collector, "call_with_vendor_guard", lambda _vendor, fn: fn())
    saved: dict[str, object] = {}
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.save_cached_daily",
        lambda ticker, records: (
            saved.update({"ticker": ticker, "records": records}) or "cached"
        ),
    )

    rows = collector.get_daily_tushare(
        "000001.SZ", start_date="2026-07-01", end_date="2026-07-10"
    )
    by_date = {r["trade_date"].strftime("%Y%m%d"): r for r in rows}
    # Latest day: factor ratio = 1.0 → close unchanged
    assert by_date["20260710"]["close"] == pytest.approx(10.5)
    # Older day: factor 1.0 / latest 2.0 = 0.5 → close = 5.25
    assert by_date["20260709"]["close"] == pytest.approx(5.25)
    # data_source stamped on all records
    for r in rows:
        assert r["data_source"] == "tushare"
        assert r["code"] == "000001.SZ"
    # daily + adj_factor each called once
    methods_called = [c[0] for c in fake_tushare_pro.calls]
    assert methods_called == ["daily", "adj_factor"]
    assert saved["ticker"] == "000001.SZ"


def test_get_daily_tushare_raises_when_empty(monkeypatch, fake_tushare_pro):
    monkeypatch.setenv("TUSHARE_TOKEN", "fake-token-for-test")
    _patch_tushare_module(monkeypatch, fake_tushare_pro)
    monkeypatch.setattr(collector, "_vendor_jitter", lambda *a, **k: None)
    monkeypatch.setattr(
        collector, "call_with_vendor_guard", lambda _vendor, fn: pd.DataFrame()
    )

    with pytest.raises(NoMarketDataError):
        collector.get_daily_tushare(
            "000001.SZ", start_date="2026-07-10", end_date="2026-07-10"
        )


# ---------------------------------------------------------------------------
# get_etf_universe_tushare
# ---------------------------------------------------------------------------


def test_get_etf_universe_tushare_normalizes_records(monkeypatch, fake_tushare_pro):
    monkeypatch.setenv("TUSHARE_TOKEN", "fake-token-for-test")
    _patch_tushare_module(monkeypatch, fake_tushare_pro)
    monkeypatch.setattr(collector, "_vendor_jitter", lambda *a, **k: None)
    monkeypatch.setattr(collector, "call_with_vendor_guard", lambda _vendor, fn: fn())

    rows = collector.get_etf_universe_tushare(trade_date="2026-07-10")
    assert len(rows) == 1
    assert rows[0]["code"] == "512480.SH"
    assert rows[0]["ts_code"] == "512480.SH"
    assert rows[0]["name"] == "半导体ETF"
    assert rows[0]["management"] == "国泰基金"
    assert rows[0]["data_source"] == "tushare"
    assert rows[0]["trade_date"] == "2026-07-10"


def test_get_etf_universe_tushare_uses_fund_basic_with_market_e(
    monkeypatch, fake_tushare_pro
):
    """fund_basic must be called with market='E' (Tushare ETF universe filter)."""
    monkeypatch.setenv("TUSHARE_TOKEN", "fake-token-for-test")
    _patch_tushare_module(monkeypatch, fake_tushare_pro)
    monkeypatch.setattr(collector, "_vendor_jitter", lambda *a, **k: None)
    monkeypatch.setattr(collector, "call_with_vendor_guard", lambda _vendor, fn: fn())
    collector.get_etf_universe_tushare()
    assert fake_tushare_pro.calls[0] == (
        "fund_basic",
        {"market": "E", "status": "L"},
    )


# ---------------------------------------------------------------------------
# get_etf_daily_tushare
# ---------------------------------------------------------------------------


def test_get_etf_daily_tushare_does_not_apply_qfq(monkeypatch, fake_tushare_pro):
    """ETFs don't split — qfq must be False; adj_factor is not fetched."""
    monkeypatch.setenv("TUSHARE_TOKEN", "fake-token-for-test")
    _patch_tushare_module(monkeypatch, fake_tushare_pro)
    monkeypatch.setattr(collector, "_vendor_jitter", lambda *a, **k: None)
    monkeypatch.setattr(collector, "call_with_vendor_guard", lambda _vendor, fn: fn())
    saved: dict[str, object] = {}
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.save_cached_etf_daily",
        lambda code, records: (
            saved.update({"code": code, "records": records}) or "cached"
        ),
    )

    rows = collector.get_etf_daily_tushare(
        "512480.SH", start_date="2026-07-10", end_date="2026-07-10"
    )
    assert rows[0]["code"] == "512480.SH"
    # Raw close — no qfq applied
    assert rows[0]["close"] == pytest.approx(1.05)
    assert rows[0]["data_source"] == "tushare"
    # adj_factor should NOT have been called
    assert all(c[0] != "adj_factor" for c in fake_tushare_pro.calls)
    assert saved["code"] == "512480.SH"


def test_get_etf_daily_tushare_requires_code(monkeypatch, fake_tushare_pro):
    monkeypatch.setenv("TUSHARE_TOKEN", "fake-token-for-test")
    _patch_tushare_module(monkeypatch, fake_tushare_pro)
    with pytest.raises(NoMarketDataError):
        collector.get_etf_daily_tushare("")


# ---------------------------------------------------------------------------
# get_financial_tushare
# ---------------------------------------------------------------------------


def test_get_financial_tushare_returns_fina_indicator_snapshot(
    monkeypatch, fake_tushare_pro
):
    monkeypatch.setenv("TUSHARE_TOKEN", "fake-token-for-test")
    _patch_tushare_module(monkeypatch, fake_tushare_pro)
    monkeypatch.setattr(collector, "_vendor_jitter", lambda *a, **k: None)
    monkeypatch.setattr(collector, "call_with_vendor_guard", lambda _vendor, fn: fn())
    saved: dict[str, object] = {}
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.save_cached_financial",
        lambda ticker, records: (
            saved.update({"ticker": ticker, "records": records}) or "cached"
        ),
    )

    rows = collector.get_financial_tushare("000001.SZ")
    assert len(rows) == 1
    assert rows[0]["code"] == "000001.SZ"
    assert rows[0]["data_source"] == "tushare"
    assert rows[0]["eps"] == 1.20
    assert rows[0]["bvps"] == 15.5
    assert rows[0]["end_date"] == "20260331"
    assert saved["ticker"] == "000001.SZ"
    # fina_indicator must be called with limit=8
    assert fake_tushare_pro.calls[0] == (
        "fina_indicator",
        {"ts_code": "000001.SZ", "limit": 8},
    )


# ---------------------------------------------------------------------------
# Vendor registration
# ---------------------------------------------------------------------------


def test_tushare_registered_in_vendor_router():
    """Tushare implementations must be wired into the vendor registry."""
    from advanced_trading_agent.data_agent.vendor_router import get_vendor_impl

    assert get_vendor_impl("get_daily", "tushare") is collector.get_daily_tushare
    assert (
        get_vendor_impl("get_financial", "tushare") is collector.get_financial_tushare
    )
    assert (
        get_vendor_impl("get_etf_daily", "tushare") is collector.get_etf_daily_tushare
    )
    assert (
        get_vendor_impl("get_etf_universe", "tushare")
        is collector.get_etf_universe_tushare
    )


# ---------------------------------------------------------------------------
# Environment: TUSHARE_TOKEN
# ---------------------------------------------------------------------------


def test_env_example_mentions_tushare_token():
    """Regression: .env.example should advertise the TUSHARE_TOKEN variable."""
    from pathlib import Path

    env_path = Path(__file__).resolve().parents[1] / ".env.example"
    content = env_path.read_text(encoding="utf-8")
    assert "TUSHARE_TOKEN" in content
