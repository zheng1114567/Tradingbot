# [S4] pre_roundtable_evidence 节点（Round 1 前的 evidence 收集 + data_status 上报）

- **Type**: feature-slice (vertical, end-to-end)
- **Date**: 2026-08-01
- **Parent**: `docs/research/review-round-2-2026-08-01.md` §G2 (G4 决策)
- **Depends on**: 0002 (S1), 0003 (S2), 0004 (S3)
- **Blocks**: 0006 (S5)

## What to build

新加 `pre_roundtable_evidence` LangGraph 节点（Q4 拍板 A 方案），在 Round 1 之前跑：收集 industry_quality + etf_microstructure 输出，检查 data_status，统一上报到 vote_aggregator 触发 NEUTRAL 优先路径。

**Vertical slice 全要素**：

1. `graph/workflow.py` — 新加 `pre_roundtable_evidence_node`：
   - 输入：industry_quality AgentStance + etf_microstructure AgentStance + tier2_data
   - 处理：合并 `data_dimensions_degraded` 列表 + 检查 `data_status`
   - 输出：`PreRoundtableEvidenceReport(data_status, data_dimensions_degraded, evidence_refs: list[str])`
2. `tool_nodes/pre_roundtable_evidence.py`（新建 tool_node，不是 Agent）— 实现 evidence 收集 + 上报
3. `tool_nodes/registry.py` — 注册 `pre_roundtable_evidence` tool_node
4. `roundtable/vote_aggregator.py`（S3 实现 + S4 集成）— 接到 `PreRoundtableEvidenceReport.data_status=insufficient` → 触发 NEUTRAL 优先路径
5. `agents/system_agent.py`（P0 准备 + S4 集成）— `_apply_soft_assessment_override` 在 pre_roundtable_evidence 输出后检查 data_status，强制 NEUTRAL
6. `tests/fixtures/roundtable_pre_roundtable_evidence.json`（新建）— 混合场景：industry_quality insufficient + etf ok + 4 席看多 → 决策 NEUTRAL
7. `tests/test_pre_roundtable_evidence.py`（新建）— 至少 3 个 case（all ok / industry insufficient / etf insufficient / both insufficient）

## Acceptance criteria

- [ ] `pre_roundtable_evidence_node` 挂入 workflow，在 Round 1 之前
- [ ] 节点输出 `data_dimensions_degraded: list[str]` + `evidence_refs: list[str]`
- [ ] 联动 vote_aggregator：data_status=insufficient → 决策 NEUTRAL
- [ ] 4 席看多但 industry_quality insufficient → 最终决策 NEUTRAL（不是 RECOMMEND）
- [ ] 4 席看多 + industry ok + etf insufficient → 决策 NEUTRAL
- [ ] 4 席看多 + 都 ok → 决策 RECOMMEND
- [ ] tool_nodes/registry.py 注册 pre_roundtable_evidence
- [ ] `pytest tests/test_pre_roundtable_evidence.py -v` 全过
- [ ] `pytest -m "not live and not network"` 全过
- [ ] `ruff check .` + `ruff format --check .` 全过

## Blocked by

- 0002 (S1 industry_quality node)
- 0003 (S2 etf_microstructure node)
- 0004 (S3 vote_aggregator 实现)

## Reference

- `docs/ADR/0008-roundtable-convergence-rules.md` v2 §决策 5
- `docs/ADR/0011-system-decision-neutral-enum.md` §决策 4 NEUTRAL 触发
- `AGENTS.md` §3.5 工具白名单
- 评审报告 §G2 G4 决策

## Notes

- pre_roundtable_evidence **不是 Agent**，是 tool_node（不挂 spec，挂 tool_nodes/registry.py）
- 4 席圆桌 Agent（Hedger/Policy/Unlocks/Risk）通过 pre_roundtable_evidence 节点拿到 evidence 后做 stance
- 节点位置：在 industry_quality_node + etf_microstructure_node 之后，Round 1 之前
