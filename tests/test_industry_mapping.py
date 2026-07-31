"""S1-A — industry_mapping 静态字典 + lookup 函数单测.

Tracks:
- issue 0002 S1 (industry_quality end-to-end) acceptance 1
  ("data_agent/industry_mapping.py 静态字典 10 申万 ↔ 30 中证")
- ADR-0011 §决策 4 (NEUTRAL 触发 — mapping 缺失是入口信号)

S1-A scope（issue 0002 §"绝对不要做" + 本任务 §范围）：
- 只测 lookup_csi_to_sw / lookup_sw_to_csi 行为契约
- 不测 industry_quality_node / vote_aggregator / spec 内容（那些在 test_industry_quality_node.py
  / test_specs_industry_quality.py 里）

不回滚成本:
- 删这个文件 + industry_mapping.py 即可
"""

from __future__ import annotations

from advanced_trading_agent.data_agent import industry_mapping
from advanced_trading_agent.data_agent.industry_mapping import (
    lookup_csi_to_sw,
    lookup_sw_to_csi,
)


# ============================================================
# 1. lookup_csi_to_sw 命中/缺失 2 case (issue 0002 acceptance 1)
# ============================================================


class TestLookupCsiToSw:
    """Acceptance: lookup_csi_to_sw 命中 → SW 一级行业名, 缺失 → None."""

    def test_lookup_csi_to_sw_hit(self) -> None:
        # 验收: 命中常见行业 "中证白酒" → SW 一级 "食品饮料"
        result = lookup_csi_to_sw("中证白酒")
        assert result is not None, "中证白酒 must hit CSI_TO_SW (行业覆盖 ~10% ETF)"
        assert result == "食品饮料", f"中证白酒 must map to 食品饮料, got {result!r}"
        # 同时确认是 SW 一级行业集合之一
        assert result in industry_mapping.SW_L1_NAMES, (
            f"result {result!r} must be in SW_L1_NAMES, got {industry_mapping.SW_L1_NAMES}"
        )

    def test_lookup_csi_to_sw_miss(self) -> None:
        # 验收: 缺失行业 (中证光伏产业 — S1 故意不纳入, 评审 P0-1 案例) → None
        result = lookup_csi_to_sw("中证光伏产业")
        assert result is None, (
            f"中证光伏产业 must miss (S1 静态字典不覆盖, 触发 NEUTRAL 路径), got {result!r}"
        )


# ============================================================
# 2. 字典规模验收 (issue 0002 acceptance 1: 10 申万 + ~30 中证)
# ============================================================


class TestIndustryMappingScale:
    """Acceptance: 10 申万一级行业 + 30+ 中证三级行业."""

    def test_sw_l1_names_count(self) -> None:
        # 验收: 10 申万一级行业 (issue 0002 acceptance 1)
        assert len(industry_mapping.SW_L1_NAMES) >= 10, (
            f"SW_L1_NAMES must have ≥10 industries, got {len(industry_mapping.SW_L1_NAMES)}"
        )

    def test_csi_to_sw_count(self) -> None:
        # 验收: ~30 中证三级行业 (issue 0002 acceptance 1, ±5 tolerance)
        assert len(industry_mapping.CSI_TO_SW) >= 25, (
            f"CSI_TO_SW must have ≥25 codes (target ~30), got {len(industry_mapping.CSI_TO_SW)}"
        )


# ============================================================
# 3. lookup_sw_to_csi 反向映射契约
# ============================================================


class TestLookupSwToCsi:
    """Acceptance: lookup_sw_to_csi 命中 → list, 缺失 → []."""

    def test_lookup_sw_to_csi_known_returns_nonempty(self) -> None:
        # 验收: 给定 "电子", 至少返回一个中证指数名
        result = lookup_sw_to_csi("电子")
        assert isinstance(result, list)
        assert len(result) >= 1, f"电子 must map to ≥1 CSI, got {result!r}"
        # 反向映射必含的 case (CSI_TO_SW["中证半导体"] = "电子")
        assert "中证半导体" in result, (
            f"电子 → CSI must include 中证半导体, got {result!r}"
        )

    def test_lookup_sw_to_csi_unknown_returns_empty(self) -> None:
        # 验收: 未知 SW → 空 list (而不是抛 KeyError)
        result = lookup_sw_to_csi("不存在的申万行业XYZ")
        assert result == [], f"unknown SW must return [], got {result!r}"
