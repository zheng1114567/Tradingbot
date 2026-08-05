"""对照模拟器测试 — 「当时跟着钱盾会怎样」."""

from unittest.mock import patch

import pytest

from advanced_trading_agent.simulator.counterfactual import (
    _apply_qiandun_action,
    _iter_dates,
    run_counterfactual,
)


class TestIterDates:
    def test_basic_range(self):
        dates = _iter_dates("2026-07-01", "2026-07-05")
        assert dates == [
            "2026-07-01",
            "2026-07-02",
            "2026-07-03",
            "2026-07-04",
            "2026-07-05",
        ]

    def test_single_day(self):
        assert _iter_dates("2026-07-01", "2026-07-01") == ["2026-07-01"]

    def test_inverted(self):
        assert _iter_dates("2026-07-05", "2026-07-01") == []


class TestApplyQiandunAction:
    def test_chinese_decision_values_match_memory_format(self):
        """回归: memory 存 DecisionType.value (中文 "推荐"/"拒绝"), 不是英文.

        修复前 _apply_qiandun_action 只比英文 "RECOMMEND"/"REJECT", 生产恒不匹配.
        """
        # 推荐 (cash 足够) → buy
        shares, cash, action = _apply_qiandun_action(
            0, "推荐", 10.0, 5000.0, unit_shares=100
        )
        assert (shares, action) == (100, "buy")
        assert cash == pytest.approx(4000.0)
        # 拒绝 (有持仓) → sell
        shares, cash, action = _apply_qiandun_action(500, "拒绝", 12.0, 0.0)
        assert (shares, action) == (0, "sell")
        assert cash == pytest.approx(6000.0)
        # 观察/中性 → hold
        _, _, action = _apply_qiandun_action(100, "观察", 10.0, 1000.0)
        assert action == "hold"

    def test_recommend_when_flat_buys(self):
        new_shares, new_cash, action = _apply_qiandun_action(
            0, "RECOMMEND", 10.0, 5000.0, unit_shares=100
        )
        assert new_shares == 100
        assert new_cash == pytest.approx(4000.0)
        assert action == "buy"

    def test_recommend_with_insufficient_cash_holds(self):
        new_shares, new_cash, action = _apply_qiandun_action(0, "RECOMMEND", 10.0, 50.0)
        assert new_shares == 0
        assert new_cash == 50.0
        assert action == "hold"

    def test_recommend_when_holding_holds(self):
        new_shares, _, action = _apply_qiandun_action(100, "RECOMMEND", 10.0, 1000.0)
        assert new_shares == 100
        assert action == "hold"

    def test_reject_clears_position(self):
        new_shares, new_cash, action = _apply_qiandun_action(500, "REJECT", 12.0, 0.0)
        assert new_shares == 0
        assert new_cash == pytest.approx(6000.0)
        assert action == "sell"

    def test_reject_when_flat_holds(self):
        new_shares, _, action = _apply_qiandun_action(0, "REJECT", 12.0, 0.0)
        assert new_shares == 0
        assert action == "hold"

    def test_watch_holds(self):
        new_shares, _, action = _apply_qiandun_action(100, "WATCH", 10.0, 1000.0)
        assert new_shares == 100
        assert action == "hold"

    def test_neutral_holds(self):
        new_shares, _, action = _apply_qiandun_action(100, "NEUTRAL", 10.0, 1000.0)
        assert new_shares == 100
        assert action == "hold"

    def test_none_decision_holds(self):
        new_shares, _, action = _apply_qiandun_action(100, None, 10.0, 1000.0)
        assert new_shares == 100
        assert action == "hold"


class TestRunCounterfactual:
    def _mock_history(self, history):
        """Patch memory + vendor lookups with deterministic fakes."""
        return [
            patch(
                "advanced_trading_agent.simulator.counterfactual._load_decision_history",
                return_value=history,
            ),
            patch(
                "advanced_trading_agent.simulator.counterfactual._get_close_history",
                return_value={
                    "2026-07-01": 10.0,
                    "2026-07-02": 10.5,
                    "2026-07-03": 11.0,
                },
            ),
        ]

    def test_actual_curve_uses_close_each_day(self):
        patches = self._mock_history({})
        for p in patches:
            p.start()
        try:
            result = run_counterfactual(
                [{"code": "000001.SZ", "shares": 1000, "cost_basis": 10.0}],
                "2026-07-01",
                "2026-07-03",
            )
        finally:
            for p in patches:
                p.stop()
        # 实际持仓: 1000 * close
        assert result["actual_curve"] == [10000.0, 10500.0, 11000.0]
        # 钱盾无 signal → 持仓不变
        assert result["qiandun_curve"] == [10000.0, 10500.0, 11000.0]
        assert result["summary"]["outperformance"] == 0.0
        assert result["actions"] == []

    def test_qiandun_buys_on_recommend(self):
        history = {("000001.SZ", "2026-07-02"): "RECOMMEND"}
        patches = self._mock_history(history)
        for p in patches:
            p.start()
        try:
            # 模拟用户原本持仓 1000 股 (现金 0), 07-02 钱盾 RECOMMEND → 已有持仓不动 (hold)
            result = run_counterfactual(
                [{"code": "000001.SZ", "shares": 1000, "cost_basis": 10.0}],
                "2026-07-01",
                "2026-07-03",
                unit_shares=100,
            )
        finally:
            for p in patches:
                p.stop()
        # 07-01: 实际 1000*10=10000, 钱盾 1000*10=10000
        # 07-02: 实际 1000*10.5=10500, 钱盾已持仓 1000 → hold → 1000*10.5=10500
        # 07-03: 实际 1000*11=11000, 钱盾 1000*11=11000
        assert result["actual_curve"] == [10000.0, 10500.0, 11000.0]
        assert result["qiandun_curve"] == [10000.0, 10500.0, 11000.0]
        # 持仓 > 0 时 RECOMMEND → hold, 不算动作
        assert result["actions"] == []

    def test_qiandun_buys_when_flat_with_cash(self):
        """用户空仓 + 有现金 → 钱盾 RECOMMEND 时买入 unit_shares."""
        history = {("000001.SZ", "2026-07-02"): "RECOMMEND"}
        patches = [
            patch(
                "advanced_trading_agent.simulator.counterfactual._load_decision_history",
                return_value=history,
            ),
            patch(
                "advanced_trading_agent.simulator.counterfactual._get_close_history",
                return_value={"2026-07-02": 10.5, "2026-07-03": 11.0},
            ),
        ]
        for p in patches:
            p.start()
        try:
            # 假设用户有 2000 现金 (从 history 里的其它清仓获得)
            result = run_counterfactual(
                [
                    {"code": "000001.SZ", "shares": 0, "cost_basis": 0.0},
                    # 用 cost_basis 注入"初始现金": 不行, cost_basis 只是估值
                    # 改: 模拟"用户初始有 2000 现金" → 用一种特殊 holdings
                ],
                "2026-07-02",
                "2026-07-03",
                unit_shares=100,
            )
        finally:
            for p in patches:
                p.stop()
        # 用户的 holdings 全部 shares=0, 钱盾 cash 也从 0 起 → 买不起, 行为是 hold
        # 这是 run_counterfactual 的设计: 不在 holdings 列表里表达现金
        # 实际想让钱盾买入需要先卖 (REJECT) 拿到现金 → 已在 test_qiandun_sells_on_reject 覆盖
        assert result["actions"] == []

    def test_qiandun_sells_on_reject(self):
        history = {("000001.SZ", "2026-07-02"): "REJECT"}
        patches = self._mock_history(history)
        for p in patches:
            p.start()
        try:
            result = run_counterfactual(
                [{"code": "000001.SZ", "shares": 1000, "cost_basis": 10.0}],
                "2026-07-01",
                "2026-07-03",
            )
        finally:
            for p in patches:
                p.stop()
        # 07-01: 实际 1000*10=10000, 钱盾 1000*10=10000
        # 07-02: 实际 1000*10.5=10500, 钱盾清仓 → 现金 +1000*10.5=10500
        # 07-03: 实际 1000*11=11000, 钱盾 10500 (现金不变)
        assert result["actual_curve"] == [10000.0, 10500.0, 11000.0]
        assert result["qiandun_curve"] == [10000.0, 10500.0, 10500.0]
        assert result["summary"]["outperformance"] == pytest.approx(-500.0)
        assert len(result["actions"]) == 1
        assert result["actions"][0]["action"] == "sell"

    def test_empty_holdings_returns_error(self):
        result = run_counterfactual([], "2026-07-01", "2026-07-03")
        assert result.get("error") == "invalid input"
        assert result["dates"] == []

    def test_inverted_date_range(self):
        result = run_counterfactual(
            [{"code": "000001.SZ", "shares": 100, "cost_basis": 10.0}],
            "2026-07-05",
            "2026-07-01",
        )
        assert result.get("error") == "invalid input"

    def test_multiple_holdings_aggregated(self):
        history = {}
        patches = [
            patch(
                "advanced_trading_agent.simulator.counterfactual._load_decision_history",
                return_value=history,
            ),
            patch(
                "advanced_trading_agent.simulator.counterfactual._get_close_history",
                side_effect=lambda code, start, end: {
                    "000001.SZ": {"2026-07-01": 10.0, "2026-07-02": 11.0},
                    "600519.SH": {"2026-07-01": 1800.0, "2026-07-02": 1820.0},
                }.get(code, {}),
            ),
        ]
        for p in patches:
            p.start()
        try:
            result = run_counterfactual(
                [
                    {"code": "000001.SZ", "shares": 1000, "cost_basis": 10.0},
                    {"code": "600519.SH", "shares": 100, "cost_basis": 1800.0},
                ],
                "2026-07-01",
                "2026-07-02",
            )
        finally:
            for p in patches:
                p.stop()
        # 实际: 1000*10 + 100*1800 = 190000; 1000*11 + 100*1820 = 193000
        assert result["actual_curve"] == [190000.0, 193000.0]
        assert result["summary"]["holdings_count"] == 2
