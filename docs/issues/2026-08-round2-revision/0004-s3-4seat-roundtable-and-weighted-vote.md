# [S3] 4 席圆桌 + 加权 + contradiction_detector 6 pattern (H/P/U/R)

- **Type**: feature-slice (vertical, end-to-end)
- **Date**: 2026-08-01
- **Parent**: `docs/research/review-round-2-2026-08-01.md` §G3 (权重)
- **Depends on**: 0001 (P0)
- **Blocks**: 0005 (S4), 0006 (S5)

## What to build

圆桌从现状 4 席命名 (M/E/A/R) 适配为新 4 席 (H/P/U/R) + 加权计算实现 + contradiction_detector 重写为 6 pattern：

- **Hedger** (对冲视角, 0.20) — 宏观对冲/海外联动
- **Policy** (政策视角, 0.15) — 政策导向/监管
- **Unlocks** (资金视角, 0.15) — 解禁/减持/北向资金
- **Risk** (风险视角, 0.05) — 风险经理（已存在，仅改命名）

总权重 sum = 0.55（即 ADR-0009 v2 量化指标 5.5/10，标准化 ±0.20 × 5.5 = ±1.1）

**Vertical slice 全要素**：

1. `roundtable/vote_aggregator.py`（S1 stub 升级为完整实现）— `aggregate_with_neutral_check(stance_list, tier2_data, weights, min_consensus_pct=0.60)`：
   - NEUTRAL 优先检查（S4 集成时启用，本 issue 准备好接口）
   - 4 席加权计算 sum=5.5
   - normalized_score = weighted_score / total_weight
   - 通过阈值 +1.1 → RECOMMEND / -1.1 → REJECT
   - min_consensus_pct=0.60（>= 60% 同向）
2. `roundtable/contradiction_detector.py`（重写）— 8 pattern → 6 pattern 适配 H/P/U/R：
   - P1: Hedger vs Policy 极端反向（±0.5 分位）
   - P2: Policy vs Unlocks 政策与资金背离
   - P3: Unlocks vs Risk 资金与风险背离
   - P4: Hedger vs Risk 对冲与风险背离
   - P5: 流动性 vs 估值（保留 from 现状）
   - P6: 时序错位（短期 vs 中期）
3. `agents/specs.py` — 4 席圆桌 Agent spec 加 `weight` 字段；4 席命名改 H/P/U/R
4. `web/static/console.js` — round-seat 渲染 M/E/A/R → H/P/U/R（4 席）替代
5. `tests/fixtures/roundtable_4seat_consensus.json`（新建）— 4 席一致看多 → RECOMMEND
6. `tests/fixtures/roundtable_4seat_contradiction.json`（新建）— 4 席矛盾 → WATCH + contradiction 触发
7. `tests/test_vote_aggregator.py`（新建）— 4 case（4席一致多 / 4席一致空 / 4席矛盾 / NEUTRAL 优先）
8. `tests/test_contradiction_detector.py`（新建）— 6 pattern 各 1 case

## Acceptance criteria

- [ ] `vote_aggregator.aggregate_with_neutral_check` 函数完整实现：NEUTRAL 优先 + 4 席加权 sum=5.5 + normalized ±1.1 阈值
- [ ] 4 席一致看多（每席 +1.0）→ RECOMMEND (normalized_score=+1.0 ≥ +1.1 阈值? 实际需验证，详见 ADR-0009 v2）
- [ ] 4 席一致看空 → REJECT
- [ ] 4 席矛盾 (Hedger +1, Policy -1, Unlocks +1, Risk -1) → contradiction_detector 命中 P1/P3 → WATCH
- [ ] 6 pattern 实现并可识别
- [ ] `console.js` round-seat 显示 H/P/U/R 替代 M/E/A/R
- [ ] `pytest tests/test_vote_aggregator.py tests/test_contradiction_detector.py -v` 全过
- [ ] `pytest -m "not live and not network"` 全过
- [ ] `ruff check .` + `ruff format --check .` 全过

## Blocked by

- 0001 (P0 schema)

## Reference

- `docs/ADR/0008-roundtable-convergence-rules.md` v2 §决策 6 V3 规则
- `docs/ADR/0009-vote-weights.md` v2 §量化指标 / §决策 1
- 评审报告 §G3 Token 成本/延迟

## Notes

- 阈值 +1.1 是 normalized（weighted/total_weight），原 ±0.20 标准化在 ADR-0009 v2 §决策 1
- 4 席总权重 5.5/10（不是 1.0），因为 ADR-0009 v2 把行业 quality / etf microstructure 拆出去作为前置节点（pre_roundtable_evidence）
- console.js 4 席颜色：Hedger=#0d6efd, Policy=#6f42c1, Unlocks=#fd7e14, Risk=#dc3545
