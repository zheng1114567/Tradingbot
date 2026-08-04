"""Portfolio observation-pool backtest tests."""

from __future__ import annotations

import pandas as pd

from advanced_trading_agent.backtest.portfolio import ObservationPortfolioBacktester


def test_portfolio_backtest_enters_next_day_and_records_trade():
    dates = pd.date_range("2026-07-10", periods=8, freq="B")
    signals = pd.DataFrame(
        {
            "signal_date": [dates[0]],
            "code": ["000001.SZ"],
            "decision": ["推荐"],
            "score": [9.0],
            "alpha_source": ["factor"],
        }
    )
    prices = pd.DataFrame(
        {
            "trade_date": list(dates),
            "code": ["000001.SZ"] * len(dates),
            "open": [10, 11, 12, 13, 14, 15, 16, 17],
            "close": [10.5, 11.5, 12.5, 13.5, 14.5, 15.5, 16.5, 17.5],
        }
    )

    result = ObservationPortfolioBacktester(holding_days=3).run(signals, prices)

    assert result.summary["trade_count"] == 1
    assert result.trades.iloc[0]["entry_date"] == dates[1].date().isoformat()
    assert result.trades.iloc[0]["actual_exit_date"] == dates[4].date().isoformat()
    assert result.summary["total_return"] > 0


def test_portfolio_backtest_respects_max_positions():
    dates = pd.date_range("2026-07-10", periods=8, freq="B")
    signals = pd.DataFrame(
        {
            "signal_date": [dates[0], dates[0]],
            "code": ["000001.SZ", "000002.SZ"],
            "decision": ["推荐", "推荐"],
            "score": [1.0, 9.0],
        }
    )
    prices = pd.DataFrame(
        [
            {"trade_date": day, "code": code, "open": 10.0, "close": 10.5}
            for day in dates
            for code in ["000001.SZ", "000002.SZ"]
        ]
    )

    result = ObservationPortfolioBacktester(max_positions=1, holding_days=2).run(
        signals, prices
    )

    assert result.summary["trade_count"] == 1
    assert result.trades.iloc[0]["code"] == "000002.SZ"


def _price_rows(dates, opens, closes, pre_closes, names=None, volumes=None):
    rows = []
    for i, day in enumerate(dates):
        rows.append(
            {
                "trade_date": day,
                "code": "000001.SZ",
                "open": opens[i],
                "close": closes[i],
                "pre_close": pre_closes[i],
                **({"name": names[i]} if names else {}),
                **({"volume": volumes[i]} if volumes else {}),
            }
        )
    return rows


def test_portfolio_skips_limit_up_entry():
    dates = pd.date_range("2026-07-10", periods=8, freq="B")
    signals = pd.DataFrame(
        {
            "signal_date": [dates[0]],
            "code": ["000001.SZ"],
            "decision": ["推荐"],
            "score": [9.0],
        }
    )
    # dates[1] (entry day) 收盘 11.0 vs pre_close 10.0 = +10% → 涨停不可买
    closes = [10.5, 11.0, 11.0, 11.0, 11.0, 11.0, 11.0, 11.0]
    opens = [10.0, 11.0, 11.0, 11.0, 11.0, 11.0, 11.0, 11.0]
    pre = [10.0, 10.0, 11.0, 11.0, 11.0, 11.0, 11.0, 11.0]
    prices = pd.DataFrame(_price_rows(dates, opens, closes, pre))

    result = ObservationPortfolioBacktester(holding_days=3).run(signals, prices)
    assert result.summary["trade_count"] == 0


def test_portfolio_skips_st_entry():
    dates = pd.date_range("2026-07-10", periods=8, freq="B")
    signals = pd.DataFrame(
        {
            "signal_date": [dates[0]],
            "code": ["000001.SZ"],
            "decision": ["推荐"],
            "score": [9.0],
        }
    )
    closes = [10.5] * 8
    opens = [10.0] * 8
    pre = [10.0, 10.0] + [10.5] * 6
    names = ["*ST 某股"] * 8
    prices = pd.DataFrame(_price_rows(dates, opens, closes, pre, names=names))

    result = ObservationPortfolioBacktester(holding_days=3).run(signals, prices)
    assert result.summary["trade_count"] == 0


def test_portfolio_exit_defers_on_limit_down():
    dates = pd.date_range("2026-07-10", periods=8, freq="B")
    signals = pd.DataFrame(
        {
            "signal_date": [dates[0]],
            "code": ["000001.SZ"],
            "decision": ["推荐"],
            "score": [9.0],
        }
    )
    # 正常日 +9% 以内; dates[3] (到期日) 跌停 (-10%) → 不可卖, 顺延到 dates[4]
    closes = [10.5, 10.8, 10.9, 9.0, 10.5, 10.5, 10.5, 10.5]
    opens = [10.0, 10.5, 10.8, 10.9, 9.0, 10.5, 10.5, 10.5]
    pre = [10.0, 10.5, 10.8, 10.9, 10.0, 10.5, 10.5, 10.5]
    prices = pd.DataFrame(_price_rows(dates, opens, closes, pre))

    result = ObservationPortfolioBacktester(holding_days=2).run(signals, prices)
    assert result.summary["trade_count"] == 1
    # dates[1] 买入, holding_days=2 → 到期 dates[3], 跌停顺延 → dates[4] 卖出
    assert result.trades.iloc[0]["actual_exit_date"] == dates[4].date().isoformat()
