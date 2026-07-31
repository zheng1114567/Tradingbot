# [S2] etf_microstructure Agent 端到端（NEUTRAL 路径）

- **Type**: feature-slice (vertical, end-to-end)
- **Date**: 2026-08-01
- **Parent**: `docs/research/review-round-2-2026-08-01.md` §G2 (P0-2)
- **Depends on**: 0001 (P0)
- **Blocks**: 0005 (S4), 0006 (S5)

## What to build

新增 `etf_microstructure` Agent 端到端：从 ETF 可执行性不足触发 NEUTRAL，贯穿 spec / graph node / data path (akshare) / check_etf_execution / vote_aggregator 联动 / console 渲染 / fixture / test。

**Vertical slice 全要素**：

1. `agents/specs.py` — 新加 `etf_microstructure` AgentSkillSpec（6 段齐；version=1.0.0；weight=0.20）
2. `graph/workflow.py` — 新加 `etf_microstructure_node`：调用 akshare `fund_etf_fund_info_em`（规模）+ `fund_etf_hist_em`（近 20 日均成交额）+ 计算跟踪误差（标的指数 vs ETF）
3. `agents/etf_execution.py`（新建）— `check_etf_execution(etf_code: str) -> ETFExecutionReport` 函数：3 阈值（流动性 < 5000万 ∧ 规模 < 1亿 → `data_status=insufficient`；跟踪误差 > 0.5% → `data_status=degraded`）
4. `roundtable/vote_aggregator.py`（复用 S1 stub）— `aggregate_with_neutral_check` 收到 etf_microstructure stance=NEUTRAL ∧ data_status=insufficient → NEUTRAL 优先路径
5. `web/static/console.js` — round-seat 加 `etf_microstructure` seat + NEUTRAL 灰显
6. `tests/fixtures/roundtable_etf_microstructure_neutral.json`（新建）— 1 个流动性不足场景
7. `tests/test_etf_microstructure_node.py`（新建）— 至少 2 个 case（流动性不足 / 通过）

## Acceptance criteria

- [ ] `etf_microstructure` AgentSkillSpec 6 段齐，version=1.0.0，weight=0.20
- [ ] `etf_microstructure_node` 挂入 workflow（在 industry_quality 后，Round 1 前）
- [ ] `check_etf_execution` 函数：3 阈值（流动性 / 规模 / 跟踪误差） + 返回 `ETFExecutionReport(data_status, reasons: list[str])`
- [ ] 给一个流动性不足的 ETF（mock akshare 返回日均成交 < 5000万），决策=NEUTRAL + `neutral_sources=['etf_microstructure']` + `data_dimensions_degraded=['ETF 流动性 < 5000万', 'ETF 规模 < 1亿']`
- [ ] console 灰显 NEUTRAL
- [ ] `pytest tests/test_etf_microstructure_node.py -v` 全过
- [ ] `pytest -m "not live and not network"` 全过
- [ ] `ruff check .` + `ruff format --check .` 全过

## Blocked by

- 0001 (P0 schema)

## Reference

- `docs/ADR/0011-system-decision-neutral-enum.md` §决策 4
- `docs/ADR/0008-roundtable-convergence-rules.md` v2 §决策 5
- `AGENTS.md` §3.3 Agent 必须有 spec
- 评审报告 §G2 (P0-2 etf_microstructure)

## Notes

- akshare 接口：`fund_etf_fund_info_em` (规模/费率) + `fund_etf_hist_em` (历史净值，可算日均成交额) + `fund_etf_fund_info_em` (基本信息)
- 跟踪误差 = std(ETF 日收益 - 标的指数日收益, 60日) 年化
- check_etf_execution 阈值走 `config.py` `etf_execution_thresholds` 便于调参
