# [P0] 拆 NEUTRAL 4 态决策枚举 + ADR-0008/0009/0011 落地

- **Type**: prefactor (vertical slice 的 schema 准备)
- **Date**: 2026-08-01
- **Parent**: `docs/research/review-round-2-2026-08-01.md` §8 OPEN QUESTIONS（5 个全拍板）
- **Depends on**: None — 必须最先做
- **Blocks**: 0002 (S1), 0003 (S2), 0004 (S3), 0005 (S4), 0006 (S5)

## What to build

把 4 个 OPEN QUESTIONS 拍板后的设计落到可执行代码层（不动业务逻辑，只动 schema / spec / config）：

1. `src/advanced_trading_agent/agents/schemas.py` — `DecisionType` 加 `NEUTRAL` 枚举值（rank NEUTRAL=2，RECOMMEND=3, WATCH=1, REJECT=0）
2. `src/advanced_trading_agent/agents/schemas.py` — `SystemDecision` 字段加 `neutral_sources: list[str]`（default_factory=list）+ `data_dimensions_degraded: list[str]`（default_factory=list）；`position` 字段在 NEUTRAL 时强制 None
3. `src/advanced_trading_agent/agents/system_agent.py` — `_DECISION_RANK` 字典加 `DecisionType.NEUTRAL: 2`
4. `src/advanced_trading_agent/agents/specs.py` — system Agent spec 的 `output_contract` 加 "NEUTRAL 决策 → reasoning 必写 data_status 来源 + position=None + alpha_source=[]"；memory Agent spec 的 `output_contract` 加 "NEUTRAL 决策 → 跳过 signal_attribution"
5. `src/advanced_trading_agent/config.py` — `roundtable_config` 加 `roundtable_neutral_priority=True` + `neutral_skip_attribution=True`；`decision_rubric` 加 `neutral_floor=0`
6. ADR-0008/0009/0011 顶部加 "**Status: 接受**" + "**实施状态：P0 已落地 [date]**" 链接

## Acceptance criteria

- [ ] `DecisionType` 4 态: RECOMMEND / NEUTRAL / WATCH / REJECT（顺序保持）
- [ ] `_DECISION_RANK = {RECOMMEND:3, NEUTRAL:2, WATCH:1, REJECT:0}`
- [ ] `SystemDecision.neutral_sources` 和 `data_dimensions_degraded` 字段存在，default_factory=list
- [ ] `config.py` `roundtable_neutral_priority=True` + `neutral_skip_attribution=True` + `decision_rubric.neutral_floor=0` 可读
- [ ] `pytest tests/test_system_agent_helpers.py -v` 现有测试全过（不破坏 retro-compat）
- [ ] 新增 `tests/test_neutral_decision_path.py::test_neutral_rank_and_fields` 通过
- [ ] 新增 `tests/test_neutral_decision_path.py::test_position_none_on_neutral` 通过
- [ ] `tests/fixtures/roundtable_neutral_prefactor.json` 落盘（最小: stance=neutral + data_status=insufficient + decision=NEUTRAL）
- [ ] ADR-0008/0009/0011 状态从"草案"→"接受"
- [ ] `CHANGELOG.md` 加 `feat(decision): SystemDecision 加 NEUTRAL 枚举（数据不足语义）`
- [ ] `ruff check .` + `ruff format --check .` 全过
- [ ] 现有报告 JSONL 读取路径不破坏（NEUTRAL 是新值，retro-compat OK）

## Blocked by

None — 必须最先做。

## Reference

- `docs/ADR/0008-roundtable-convergence-rules.md` (v2 §决策 6 V3 规则 18-20)
- `docs/ADR/0009-vote-weights.md` (v2 §决策 6)
- `docs/ADR/0011-system-decision-neutral-enum.md` (骨架)
- `docs/research/review-round-2-2026-08-01.md` §G2/G3/§8
- `AGENTS.md` §3.4 圆桌规则

## Notes

- **不动业务逻辑**：P0 只动 schema / spec / config，不动 vote_aggregator / contradiction_detector / graph
- **NEUTRAL 优先路径**是 S4 实现的，P0 只准备数据形状
- 现有报告 JSONL 读取用 enum 字符串匹配，NEUTRAL 是新值不破坏
