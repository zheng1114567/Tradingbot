# [S1] industry_quality Agent 端到端（NEUTRAL 路径）

- **Type**: feature-slice (vertical, end-to-end)
- **Date**: 2026-08-01
- **Parent**: `docs/research/review-round-2-2026-08-01.md` §G2 (P0-1)
- **Depends on**: 0001 (P0)
- **Blocks**: 0005 (S4), 0006 (S5)

## What to build

新增 `industry_quality` Agent 端到端：从 SW mapping 缺失触发 NEUTRAL 决策，贯穿 schema / spec / graph node / data path / vote_aggregator stub / console 渲染 / fixture / test。

**Vertical slice 全要素**：

1. `data_agent/industry_mapping.py`（新建）— 静态字典：10 申万一级行业 ↔ ~30 中证三级行业（覆盖 80%+ 主流 mapping）+ `lookup_csi_to_sw(code: str) -> str | None` + `lookup_sw_to_csi(sw_code: str) -> list[str]` + `MISSING = "sw_mapping_missing"` sentinel
2. `agents/specs.py` — 新加 `industry_quality` AgentSkillSpec（6 段: role_contract / input_contract / boundary_rules / failure_modes / few_shot / reject_phrases；version=1.0.0；weight=0.25 → 评审建议降到 0.10 因 5 年降级）
3. `graph/workflow.py` — 新加 `industry_quality_node`：调用 `industry_mapping.lookup_csi_to_sw` → 检查 mapping → 读 tier2_data → 出 AgentStance（stance=NEUTRAL ∧ data_status=insufficient 当 mapping 缺失）
4. `roundtable/vote_aggregator.py`（新建，stub 实现）— `aggregate_with_neutral_check` 函数签名预留，S4 (0005) 实现 NEUTRAL 优先路径逻辑
5. `web/static/console.js` — round-seat 渲染：加 `industry_quality` seat + NEUTRAL 灰显支持（`#6c757d` 灰色）
6. `tests/fixtures/roundtable_industry_quality_neutral.json`（新建）— 1 个 mapping 缺失场景 + 1 个 mapping 命中场景
7. `tests/test_industry_quality_node.py`（新建）— 至少 2 个 case（mapping 缺失 / mapping 命中）

## Acceptance criteria

- [ ] `data_agent/industry_mapping.py` 静态字典 10 申万 ↔ 30 中证（手写，覆盖 80%+ 主流）；`lookup_csi_to_sw` 返回 None 当 mapping 缺失
- [ ] `agents/specs.py` 有 `industry_quality` AgentSkillSpec，6 段齐，version=1.0.0，weight=0.10
- [ ] `graph/workflow.py` 有 `industry_quality_node`，挂入 Round 1（在 4 席圆桌之前或并列）
- [ ] 给一个 mapping 缺失的 ETF（如 "中证光伏产业指数" 512880），决策=NEUTRAL + `neutral_sources=['industry_quality']` + `data_dimensions_degraded=['申万 mapping 缺失: 中证光伏产业 → 申万 ???']`
- [ ] console 灰显 NEUTRAL（`#6c757d`）
- [ ] `vote_aggregator.aggregate_with_neutral_check` 函数 stub 存在（实现留给 S4）
- [ ] `pytest tests/test_industry_quality_node.py -v` 全过（含 mapping 缺失 + 命中 2 case）
- [ ] `pytest -m "not live and not network"` 全过
- [ ] `ruff check .` + `ruff format --check .` 全过

## Blocked by

- 0001 (P0 schema)

## Reference

- `docs/ADR/0011-system-decision-neutral-enum.md` §决策 4 NEUTRAL 触发
- `docs/ADR/0008-roundtable-convergence-rules.md` v2 §决策 6 V3 规则 18-20
- `AGENTS.md` §3.3 Agent 必须有 spec / §3.5 工具白名单
- 评审报告 §G2 (P0-1 industry_quality)

## Notes

- 5 年 PE 分位降级为 1-2 年分位（Q1 拍板 B），spec 的 `input_contract` 必写 `data_dimensions_degraded=['申万 5 年 PE 分位']` + `tier2_data_window='1-2 year'`
- weight 从 0.25 降到 0.10（评审建议，因 5 年降级后统计意义弱）
- vote_aggregator 在 S1 是 stub，S4 (0005) 完整实现 NEUTRAL 优先路径
