"""Vote Aggregator — 圆桌加权投票聚合器 (Round 2 / issue 0002 S1 stub).

S1 范围（issue 0002 §"绝对不要做"）：
- **只**准备 ``aggregate_with_neutral_check`` 函数签名
- **不**实现 NEUTRAL 优先路径逻辑（0005 S4 完整实现）
- **不**实现 4 席圆桌加权（hot_money / policy / unlock / risk）— 0004 S3
- **不**实现 hard_veto 短路（复用 system_agent 现有 _apply_hard_veto_override）

设计依据：
- ADR-0009 v2 §决策 1：软加权层 vote_aggregator.py
  - 每 Agent 输出 stance ∈ {upgrade, neutral, downgrade} + confidence ∈ [0,1]
  - stance_score 映射：upgrade=+1, neutral=0, downgrade=-1
  - 单 Agent 贡献 = weight × stance_score × confidence
  - 总分 = Σ 贡献 ∈ [-5.5, +5.5]
- ADR-0009 v2 §决策 6：NEUTRAL 优先路径（v2 新增，与 ADR-0011 联动）
  - 触发条件：Round 1 6 Agent 里任一 Agent stance=neutral ∧ data_status=insufficient
  - 优先于软加权映射（决策 1 阈值 ±1.1）
- ADR-0011 §决策 4：NEUTRAL 触发条件（vote_aggregator 实现）
- ADR-0008 v2 V3 规则 17-20：soft veto 必入 top_contributors / DATA_INSUFFICIENT_NEUTRAL /
  CONSENSUS_EXCLUDE_NEUTRAL / NEUTRAL_NO_ATTRIBUTION

完整实现在 0005 S4。S1 stub 仅：
- 声明函数签名
- 接受所有参数
- 返回合规 dict (含 7 个 ADR-0009 v2 §决策 6 规定的字段)
- **不**抛 NotImplementedError (让 system_agent 等 caller 可安全调用, 避免 700 测试崩)

回滚 = 删这个文件
"""

from __future__ import annotations

from typing import Any


def aggregate_with_neutral_check(
    stance_list: list[Any],
    tier2_data: dict[str, Any],
    *,
    weights: dict[str, float] | None = None,
    min_consensus_pct: float = 0.60,
) -> dict[str, Any]:
    """vote_aggregator v2 — NEUTRAL 优先路径 (S1 stub).

    **S1 stub 实现**：返回默认 NEUTRAL dict, 不做实际加权。
    完整实现在 0005 (S4)。Caller 拿到的 dict shape 必须稳定, 否则 system_agent
    等下游会 KeyError。

    Args:
        stance_list: 各 Agent 的 AgentStance list (roundtable/schemas.py)
            S1 stub 不读
        tier2_data: tier2 数据 (含 industry_quality / policy / unlock 等 state)
            S1 stub 不读
        weights: {agent_key: weight} — 4 席圆桌权重 (默认 ADR-0009 v2 标准)
            S1 stub 不读
        min_consensus_pct: MIN_CONSENSUS_PCT 阈值 (默认 0.60, ADR-0008 v2)
            S1 stub 不读

    Returns:
        dict with 7 keys (per ADR-0009 v2 §决策 6 AggregateResult):
            - weighted_score: float (S1 stub → 0.0)
            - normalized_score: float (S1 stub → 0.0)
            - consensus_pct: float (S1 stub → 0.0, NEUTRAL 不参与 consensus)
            - decision: str (S1 stub → "NEUTRAL", 严格保守)
            - top_contributors: list[dict] (S1 stub → [])
            - veto_sources: list[dict] (S1 stub → [])
            - neutral_sources: list[str] (S1 stub → [])
    """
    # S1 stub — 默认返回 NEUTRAL (严格保守, 让 system_agent 知道是 stub 状态)
    # S4 完整实现时会:
    #   1. 检查 stance_list 里有无 stance=neutral + data_status=insufficient
    #   2. 有 → 直接返回 NEUTRAL (覆盖加权映射)
    #   3. 没有 → 跑 4 席加权 (hot_money 1.0 + policy 1.5 + unlock 1.5 + risk 1.5)
    #   4. 检查 hard_veto 短路 (复用 system_agent 现有机制, 不分裂)
    return {
        "weighted_score": 0.0,
        "normalized_score": 0.0,
        "consensus_pct": 0.0,
        "decision": "NEUTRAL",
        "top_contributors": [],
        "veto_sources": [],
        "neutral_sources": [],
    }


# ============================================================
# S1 stub: 配套 dataclass (供 type hint / 测试, S4 完整实现)
# ============================================================


def _default_weights() -> dict[str, float]:
    """Return the ADR-0009 v2 §决策 1 default 4 席 weights.

    S1 stub: 只在测试里被引用, 不进生产路径。S4 完整实现时会合并 env override
    (ATA_VOTE_WEIGHTS__hot_money=2.0 等)。
    """
    return {
        "hot_money": 1.0,
        "policy": 1.5,
        "unlock": 1.5,
        "risk": 1.5,
    }
