"""回测引擎 ETF 模式测试 — is_etf 跳过涨跌停, 成交额门槛用 ETF 阈值."""

import pandas as pd
from datetime import date

from advanced_trading_agent.backtest.engine import BacktestEngine


def _etf_df(amount: float = 60_000_000, limit_up: bool = False) -> pd.DataFrame:
    dates = pd.date_range("2026-01-01", periods=15, freq="B")
    n = len(dates)
    return pd.DataFrame(
        {
            "trade_date": dates,
            "open": [1.0 + i * 0.01 for i in range(n)],
            "close": [1.0 + i * 0.01 for i in range(n)],
            "high": [1.0 + i * 0.01 + 0.01 for i in range(n)],
            "low": [1.0 + i * 0.01 - 0.01 for i in range(n)],
            "volume": [1_000_000] * n,
            "amount": [amount] * n,
            "pct_chg": [0.5] * n,
            "is_limit_up": [limit_up] * n,
            "is_limit_down": [False] * n,
        }
    )


def _first_date(df: pd.DataFrame) -> date:
    return df.iloc[0]["trade_date"].date()


class TestBacktestEngineEtf:
    def test_etf_skips_limit_up(self):
        engine = BacktestEngine()
        df = _etf_df(limit_up=True)  # 入场日涨停
        # 股票模式: 涨停不可买
        r_stock = engine.run_single(df, _first_date(df), "600000.SH")
        assert r_stock.tradable is False
        # ETF 模式: 跳过涨跌停检查
        r_etf = engine.run_single(df, _first_date(df), "512480.SH", is_etf=True)
        assert r_etf.tradable is True

    def test_etf_turnover_threshold(self):
        engine = BacktestEngine()
        assert engine.etf_min_amount >= 50_000_000
        # 4000 万 > 股票默认 1000 万, 但 < ETF 阈值 5000 万
        df = _etf_df(amount=40_000_000)
        r_stock = engine.run_single(df, _first_date(df), "600000.SH")
        assert r_stock.tradable is True
        r_etf = engine.run_single(df, _first_date(df), "512480.SH", is_etf=True)
        assert r_etf.tradable is False
        assert r_etf.invalid_reason == "ETF成交额过低"

    def test_etf_returns_computed(self):
        engine = BacktestEngine()
        df = _etf_df(amount=60_000_000)
        r = engine.run_single(df, _first_date(df), "512480.SH", is_etf=True)
        assert r.tradable is True
        assert r.returns
        # 至少一个持有期有收益 (未来行足够)
        assert any(v is not None for v in r.returns.values())
