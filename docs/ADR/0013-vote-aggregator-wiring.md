# ADR-0013: NEUTRAL 强制路径统一到 vote_aggregator (H1 方案 A)

| 字段     | 值                                                             |
| -------- | -------------------------------------------------------------- |
| 状态     | Accepted                                                       |
| 日期     | 2026-08-05                                                     |
| 决策者   | 用户 / verifier (code-audit-2026-08-05 H1 拍板方案 A)          |
| 影响范围 | `agents.system_agent`, `roundtable.vote_aggregator`            |
| 关联     | ADR-0011 §决策 4 / §规则 18; ADR-0012; code-audit H1           |

## 1. 背景

`docs/research/code-audit-2026-08-05.md` H1 发现 NEUTRAL 强制存在**两套实现漂移**:

- `roundtable/vote_aggregator.aggregate_with_neutral_check` — ADR-0011 §决策 4 把
  它写为**规范实现** (spec), 但生产路径 **0 调用方**。
- `agents/system_agent._apply_pre_roundtable_neutral_override` — 生产实际路径
  (post-LLM override phase, system_agent.py:895), 只读
  `pre_roundtable_evidence.data_status`, 是**另一个实现**。

风险: 改任一实现不影响另一套; 单测绿 ≠ 生产对。

## 2. 决策 (方案 A)

**把 `aggregate_with_neutral_check` 接到生产, 删除 `_apply_pre_roundtable_neutral_override`,
让 ADR-0011 的 spec 变成 runtime。**

生产只保留一个入口 `_apply_neutral_override(decision, state)`, 内部委托给
`aggregate_with_neutral_check(stance_list, tier2_data)`, 再按返回值把
`SystemDecision` 置为 NEUTRAL。

### 为什么是安全的

`aggregate_with_neutral_check` 的触发是**超集**:

1. **聚合触发** (line 139): `tier2_data["pre_roundtable_evidence"].data_status ==
   "insufficient"` → NEUTRAL。这与旧 `_apply_pre_roundtable_neutral_override`
   行为完全一致。
2. **逐席触发** (line 145): `stance_list` 中任一 `pressure == "neutral" ∧
   data_status == "insufficient"` → NEUTRAL。生产当前无符合契约的 stance
   (`AgentStance` 无 `agent`/`data_status` 字段), 逐席路径暂时不激活,
   待未来 4 席/6 席 stance 接入后自动生效。

因此空 stance_list 或仅传入现有 industry/etf stance 时, 行为与旧实现逐字节一致。

## 3. 实现

```python
# system_agent.py
def _apply_neutral_override(decision, state) -> bool:
    tier2 = dict(state.get("tier2_data") or {})
    report = state.get("pre_roundtable_evidence_report")
    if isinstance(report, dict):
        tier2.setdefault("pre_roundtable_evidence", report)
    result = aggregate_with_neutral_check(_roundtable_stances_from_state(state), tier2)
    neutral_sources = [str(x) for x in result.get("neutral_sources", [])]
    if not neutral_sources:
        return False
    decision.decision = DecisionType.NEUTRAL
    decision.position = None
    decision.alpha_source = []
    decision.neutral_sources = neutral_sources
    decision.data_dimensions_degraded = [str(x) for x in result.get("data_dimensions_degraded", [])]
    decision.reasons = [f"数据不足触发 NEUTRAL: {', '.join(neutral_sources)}", *decision.reasons]
    decision.objections = [*decision.objections, *result.get("data_dimensions_degraded", [])]
    decision.reasoning = (
        f"aggregate_with_neutral_check=NEUTRAL; "
        f"neutral_sources={neutral_sources}; "
        f"data_dimensions_degraded={decision.data_dimensions_degraded}"
    )
    return True
```

`_roundtable_stances_from_state` 收集 `industry_quality_stance` /
`etf_microstructure_stance` (现有), 未来 Round 1 各 agent 写
`{source}_stance` 后自动纳入逐席检查。

## 4. 兼容性

- `SystemDecision` schema 不变。
- NEUTRAL 语义/rank/position=None 不变 (ADR-0011)。
- 旧的 `_apply_pre_roundtable_neutral_override` 与
  `_pre_roundtable_report_from_state` 删除 (无外部调用方, 无直接测试引用)。
- 行为回归由新增 `_apply_neutral_override` 单测 + 既有
  `test_vote_aggregator` / `test_pre_roundtable_evidence` / `test_industry_quality_node`
  / `test_etf_microstructure_node` 覆盖。

## 5. 回滚

- 恢复 `_apply_pre_roundtable_neutral_override` 并改回 line 895 调用即可,
  成本 < 1 小时。

## 6. 后续

- market/event/analysis/backtest 写入 `{source}_stance` (含 agent/data_status)
  后, 逐席 NEUTRAL 触发自动激活, 需补 per-source 单测。
- H8 (contradiction_detector P5 桥) 与此无关, 单独处理。
