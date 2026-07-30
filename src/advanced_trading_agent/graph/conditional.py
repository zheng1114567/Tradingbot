"""
条件路由逻辑 — 控制 LangGraph 流程

当前工作流拓扑（参见 :mod:`graph.workflow`）：

1. ``after_risk_check_1``: 硬风控 1 通过 → Round 1, 否决 → END
2. ``after_market``: 冰点模式跳过后续深度分析
3. ``after_risk_check_2``: 当前为无条件直连 Round 2 Judge；保留函数便于未来
   接入 SOFT_VETO 时直接条件路由
4. ``after_risk_check_3``: 硬风控 3 通过 → 裁定, 否决 → END

历史变更
--------
原 ``after_round1`` 用于"Round 1 完成后判断是否进 Round 2 辩论"——当时是
真正的多轮 AutoGen 辩论子图。README 已声明 Round 2 简化为
``ContradictionDetector`` 单步检测，检测结果直接给 System Agent 作裁定参考，
不再有"是否进 Round 2 辩论"分支。``after_round1`` 因此从工作流中断开，
但保留 ``Literal`` 标注以备未来多轮辩论恢复时复用。
"""
from __future__ import annotations

from typing import Literal

from .state import AgentState


def after_risk_check_1(state: AgentState) -> Literal["round1", "end"]:
    """硬风控 1: ST/停牌/退市检查通过 → Round 1, 否决 → END"""
    risk1 = state.get("risk_check_1", {})
    if risk1.get("verdict") == "HARD_VETO":
        return "end"
    return "round1"


def after_market(state: AgentState) -> Literal["continue_round1", "skip_round1"]:
    """Market Agent 之后: 冰点模式跳过后续深度分析"""
    market = state.get("market_report_obj")
    if market and market.market_state in ("冰点",):
        return "skip_round1"
    return "continue_round1"


def after_risk_check_2(state: AgentState) -> Literal["round2_judge", "end"]:
    """硬风控 2: 流动性/涨跌停检查（当前为 pass-through, 直连 Round 2 Judge）。

    当前工作流使用无条件边 ``Risk Check 2 → Round 2 Judge``, 所以这个函数
    并未被 ``add_conditional_edges`` 调用。保留它有两个原因:

    1. 与 ``after_risk_check_1`` / ``after_risk_check_3`` 形成对称, 让所有
       硬风控节点都有对应的"如果 SOFT_VETO 时该怎么走"的占位函数。
    2. 如果未来需要在 SOFT_VETO 时跳到 Report Agent 提前结束讨论, 只需
       把它接入 ``add_conditional_edges`` 即可, 不必重新设计。
    """
    risk2 = state.get("risk_check_2", {})
    if risk2.get("verdict") == "HARD_VETO":
        return "end"
    return "round2_judge"


def after_risk_check_3(state: AgentState) -> Literal["finalize", "end"]:
    """硬风控 3: 通过则进入 System Agent 裁定, 否决 → 跳到 Report Agent 结束"""
    risk3 = state.get("risk_check_3", {})
    if risk3.get("verdict") == "HARD_VETO":
        return "end"
    return "finalize"


# 历史保留：``after_round1`` 早期用于"Round 1 完成后判断是否进 Round 2 辩论"。
# 当前架构不再有多轮辩论子图（见模块 docstring 历史变更说明），故不再导出。
# 如未来恢复辩论子图，可重新加入：
#
#     def after_round1(state: AgentState) -> Literal["round2", "finalize"]:
#         round2 = state.get("round2_state", {})
#         if round2.get("active") and not round2.get("completed"):
#             return "round2"
#         return "finalize"
