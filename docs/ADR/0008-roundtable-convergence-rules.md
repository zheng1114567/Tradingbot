# ADR-0008: 圆桌收敛硬化（MAX_ROUNDS + MIN_CONSENSUS + 提前停）— v2 diff

<!--
本文件是 v1 → v2 的 diff（不重写全文）。
v1 状态：草案（5872 字节）
v2 状态：草案（修订）
v2 触发：评审子 agent 在 review-round-2 中给出 4 条修订（G1 风险低估、G2 数据冲突、G3 context 累积、G4 fixture 缺失）+ 5 个新担心点
触发条件：保留 AGENTS.md §3 圆桌机制 / 改 pre_moderator / 改 ROUNDTABLE_RULES
v1 全文路径：docs/ADR/0008-roundtable-convergence-rules.md（v1 行号 1-95）
-->

- **状态**：接受
- **实施状态**：P0 已落地 2026-08-01（issue 0001 — DecisionType 4 态 + SystemDecision 字段 + _DECISION_RANK + config 开关 + Agent spec）
- **日期**：2026-08-01
- **决策者**：Mavis / 评审子 agent / 项目负责人
- **Supersedes**：ADR-0008 v1（行 9 状态 = 草案，行 20 引用"ETF 圆桌扩容 4→10 席"已与新方案冲突）

---

## v1 → v2 diff 清单

> 只列**有变化**的条款，**不变**的（v1 行 13-18 当前问题 1/2/3、行 23-27 受影响模块、行 30-32 涉及规约、行 36 token 预算 60k、行 38 共识阈值计算解释）保持 v1 不动。

### 改动 1：§当前问题 4（v1 行 19）— **删除整段**

```diff
- 4. ETF 圆桌扩容 4→10 席（见 ADR-0010）后，单轮 20 turns 不够，必须允许多轮 + 提前停。
```

**理由**：新方案"圆桌 4 席不扩" = hot_money + policy + unlock + risk。10 席版 ADR-0010 已被用户否决。

### 改动 2：§决策 1 max_turns 公式（v1 行 43-45）— **保留 v1，删 v1 完整版 10 席注释**

```diff
  1. **max_turns 公式**：`max_turns = roundtable_max_rounds × (n_specialists + 1)`
-    - 精简版 4 席：`max_turns = 3 × (4 + 1) = 15`
-    - 完整版 10 席：`max_turns = 3 × (10 + 1) = 33`
+    - 当前版本 4 席：`max_turns = 3 × (4 + 1) = 15`
```

### 改动 3：§决策 4 FORCE_WATCH_ON_DIVERGENCE（v1 行 53-55）— **重写**

```diff
- 4. **FORCE_WATCH_ON_DIVERGENCE**：
-   - industry_quality=极端高位 ∧ hot_money=high_board_risk=true → 强制 WATCH
-   - moderator 若判定"分歧无法解决"，写 `termination_reason=dissent`，SystemDecision 强制 WATCH
+ 4. **FORCE_WATCH_ON_DIVERGENCE（v2 修订）**：
+   - 触发条件：**任何** Round 1 Agent 报 `extreme / hard_contradiction` 标签 ∧ 圆桌加权总权重反向（=Σ weight×stance×confidence < 0）
+   - 移除原 "industry_quality=极端高位 ∧ hot_money=high_board_risk" 具体规则（v1 写死了 2 个 Agent key，新方案 industry_quality 不在圆桌）
+   - moderator 若判定"分歧无法解决"，写 `termination_reason=dissent`，SystemDecision 强制 WATCH
+   - 配套：extreme 标签由各 Agent 在 `AgentStance.reasoning` 末尾加 `[EXTREME]` 标记（specs.py ROUNDTABLE_RULES V3 规则 16）
```

### 改动 4：§决策 5 pre_moderator_veto（v1 行 57-61）— **重写（评审最关键修改）**

```diff
- 5. **`pre_moderator_veto`**（替代原 "SILENT_VETO" 命名）：
-   - 在 pre-moderator 节点（System Agent 之前）跑 `check_etf_execution`
-   - hard_veto 直接终止圆桌，`termination_reason=risk_veto`
-   - 不进加权投票（与 ADR-0009 硬通道分离联动）
-   - 与现有 `system_agent.boundary_rules.2 "圆桌出现 HARD_VETO → 强制 REJECT"` 是**互补**而非冗余：pre-moderator 提前短路，system_agent 是兜底
+ 5. **`pre_moderator_veto` 复用现有 system_agent 机制（v2 评审修订）**：
+   - **不新加 LangGraph pre_moderator 节点**（评审否决 v1 提案 — 与 system_agent 现有机制重复）
+   - 复用 `agents/system_agent.py` 的 `_apply_hard_veto_override` (行 527-) 和 `_apply_soft_veto_override` (行 553-)
+   - 实现路径：在 Round 1 evidence 汇总节点（system_agent 入口）**多跑一次** `HardRiskController.check_etf_execution()`：
+     - HARD_VETO → 立即写 `termination_reason=risk_veto`、SystemDecision.decision=REJECT、跳过 Round 2 圆桌
+     - SOFT_VETO → 写进 `risk_check_2` state、SystemDecision.risk_verdict=SOFT_VETO，进 Round 2 但 vote_aggregator 必入 top_contributors
+     - PASS → 正常进 Round 2
+   - 保留 v1 注释："与 system_agent.boundary_rules.2 互补而非冗余"，但**机制统一**到现有 system_agent，不分裂
+   - 对应图：`pipeline.py` final_decision_node → 调 `_apply_hard_veto_override`（已有）；新增 pre-check 在 `sa_round2_judge` 之前
```

**理由（评审原话）**：项目 `_apply_hard_veto_override / _apply_soft_veto_override` 已存在（`agents/system_agent.py:527-602`），新加 pre_moderator LangGraph 节点**重复建设**。应复用现有机制 + 调整触发位置。

### 改动 5：§决策 6 ROUNDTABLE_RULES V3（v1 行 63-67）— **追加 4 条 → 8 条**

```diff
  6. **ROUNDTABLE_RULES 新增 4 条（V2 → V3）**：
     - 13. MAX_ROUNDS=3; 第 3 轮仍未 converged → 强制 force_watch_reason, overall=WATCH, 不可升 RECOMMEND
     - 14. MIN_CONSENSUS_PCT=0.60; 任何升级决策前必须 ≥60% Agent 给出非 downgrade 立场
     - 15. FORCE_WATCH_ON_DIVERGENCE: industry_quality=极端高位 ∧ hot_money=high_board_risk → 强制 WATCH
     - 16. pre_moderator_veto: 任一 Agent 输出 veto 但 consensus 仍达 60% → 圆桌必须显式列出该 veto, 不得吞掉
+    - 17. SOFT_VETO_EXPLICIT（v2 新增）：soft veto 单席权重压不过 ≥3 票看多时（Σ 多数 = Σ 多数的 weight×stance×confidence ≥ 0.20 标准化绝对值），reasoning **必须 verbatim 列出**该 veto 原因（不只说"加权投票通过"）。实现：vote_aggregator 输出 `top_contributors` 时，**所有 SOFT_VETO Agent 必入**（不只前 3）
+    - 18. DATA_INSUFFICIENT_NEUTRAL（v2 新增）：data_status=insufficient ∧ 任何 Round 1 Agent stance=NEUTRAL → SystemDecision.decision **强制 NEUTRAL**（不入 RECOMMEND/WATCH/REJECT）。与 ADR-0011 联动
+    - 19. CONSENSUS_EXCLUDE_NEUTRAL（v2 新增）：MIN_CONSENSUS_PCT 计算分子分母**都排除 NEUTRAL Agent**（NEUTRAL 不算"不 downgrade"也不算"downgrade"）。例：4 席 2 看多 1 看空 1 NEUTRAL → 分子 2 / 分母 3 = 0.67 ≥ 0.60 ✓
+    - 20. NEUTRAL_NO_ATTRIBUTION（v2 新增）：NEUTRAL 决策**不入 memory_agent.signal_attribution 桶**（不更新 hit rate，不影响 30 日校准）。理由：NEUTRAL = "没数据"不是"信号"，归因无意义
```

### 改动 6：§替代方案 D（v1 行 74）— **追加替代方案 E**

```diff
  - **D. 不引入 pre_moderator 节点**（被否决）：所有 veto 都走 system_agent 兜底，延迟 + 成本 + 不可解释
+ - **E. 复用 system_agent 现有 _apply_hard_veto_override 机制（v2 新增，被采纳）**：
+   - 不新加 pre_moderator 节点，pre-check 步骤嵌入 sa_round2_judge 之前
+   - 优势：与现有 system_agent 同一份代码路径，避免分裂；hard/soft override 已通过 ≥3 单测（test_system_agent_helpers.py）
+   - 劣势：terminiation_reason 仍由 system_agent 写，不是圆桌自报；审计 trail 不如独立 pre_moderator 节点清晰
+   - 缓解：在 `system_decision_obj.audit` 字段加 `pre_check_veto_source: "system_agent" | "pre_moderator_node"`，显式标记来源
```

### 改动 7：§影响 - 监控指标（v1 行 92-95）— **追加 3 条**

```diff
  - **监控指标**：
    - `roundtable.termination_reason` 分布（converged vs max_rounds vs risk_veto vs dissent vs timeout）
    - `roundtable.rounds_actual` P50/P95
    - `roundtable.consensus_pct` 分布
    - `roundtable.token_spend` per scan
+   - `roundtable.soft_veto_overridden_count`（soft veto 压不过时被覆盖的次数，用于校准 risk 软权重）
+   - `roundtable.neutral_decision_rate`（NEUTRAL 决策占比，期望 < 10%，过高说明数据降级太多）
+   - `system_agent.pre_check_veto_source` 分布（system_agent 兜底 vs pre-moderator 短路比例）
```

### 改动 8：§影响 - Agent spec 更新（v1 行 90）— **追加**

```diff
  - **Agent spec 更新**：所有 10 个投票 Agent 的 spec 在 boundary_rules 加一条"MAX_ROUNDS=3 时若仍说不到收敛点 → 立场必须明确写 force_watch_reason"
+ - **Agent spec 更新（v2 追加）**：
+   - 4 个圆桌 Agent（hot_money / policy / unlock / risk）的 spec 在 `role_contract` 末加"我不做 X"约束：
+     - market 范围不重复（动量 / 资金）；industry_quality 范围不重复（行业景气度 / 估值）
+     - hot_money：stake 标的是"板块连板 / 资金博弈"——不重复 event 也不重复 market
+     - policy：stake 标的是"政策事件驱动"——不重复 event
+     - unlock：stake 标的是"限售解禁 / 股东减持"——不与 hot_money 重叠
+     - risk：只发 veto / SOFT_VETO / PASS 三态，**不发 upgrade 立场**（避免与 hot_money 看多冲突）
+   - system Agent spec 在 `output_contract` 加"NEUTRAL 决策 → reasoning 必写 data_status 来源"
+   - memory Agent spec 在 `output_contract` 加"NEUTRAL 决策 → 跳过 signal_attribution，不写 hit_rate"
```

### 改动 9：§影响 - 同步更新（v1 行 86-89）— **追加**

```diff
  - **同步更新**：
    - `CHANGELOG.md` 加一条 `feat(roundtable): 圆桌收敛硬化（MAX_ROUNDS=3, MIN_CONSENSUS=0.60, pre_moderator_veto）`
    - `AGENTS.md` §3.4 引用本 ADR
    - `harness/contracts/prompt_checklist.md` 加"圆桌机制必查项"
    - 新建 `tests/test_roundtable_termination.py` 和 `tests/test_roundtable_consensus.py`
+   - `tests/test_roundtable_soft_veto.py`（v2 新增，覆盖规则 17 — soft veto 单票压不过 3 看多时 verbatim 列出）
+   - `tests/test_roundtable_neutral.py`（v2 新增，覆盖规则 18-20 — NEUTRAL 触发 / CONSENSUS 排除 / 归因跳过）
+   - `tests/fixtures/roundtable_*.json` × 4（v2 新增，G4 落实：hard_veto / consensus_boundary / neutral_insufficient / historical_replay_2026-06-01）
+   - `roundtable/contradiction_detector.py` 重写（v2 新增工作：8 pattern 围绕 Market/Event/Analysis/Backtest，新方案 4 席 hot_money/policy/unlock/risk 全部失效；新增 6 个 pattern：ct_hotmoney_policy / ct_policy_unlock / ct_hotmoney_unlock / ct_risk_hotmoney / ct_risk_policy / ct_risk_unlock）
+   - `web/static/console.js` round-seat 渲染从 4 席 (market/event/analysis/risk) 改 4 席 (hot_money/policy/unlock/risk) — UI 文案同步
```

### 改动 10：§回滚成本（v1 行 84）— **追加**

```diff
  - **回滚成本**：删 TerminationCondition 注册 + 还原 max_turns + 删 ROUNDTABLE_RULES 13-16
+ - **回滚成本（v2 修订）**：上述 v1 成本 + 删 ROUNDTABLE_RULES 17-20 + 还原 `_apply_hard_veto_override` 触发位置到 sa_final 之后 + 还原 contradiction_detector 8 pattern + 还原 specs.py market/event/analysis/backtest 4 席 + 删 4 fixture
```

---

## v2 新增章节（不在 v1）

### v2 §量化指标修订（替换 v1 行 34-37）

```yaml
延迟: 单次圆桌从 ~30s → ~90s（3 轮）；autogen_timeout 120 → 300s
共识阈值: MIN_CONSENSUS_PCT=0.60（4 席版，2/3 ≥ 0.60 ✓；3 席版 2/3 ✓；NEUTRAL 排除）
总权重: 5.5（4 席：hot_money=1.0 + policy=1.5 + unlock=1.5 + risk=1.5）
通过阈值: ±1.1（=±0.20 标准化 × 总权重 5.5）
```

### v2 §决策 7（新增）

```
7. **NEUTRAL 触发的硬边界**（v2 新增，与 ADR-0011 联动）：
   - 触发条件：Round 1 6 Agent 里 **任一** Agent stance=NEUTRAL ∧ data_status=insufficient
   - SystemDecision.decision 强制 NEUTRAL，rank 顺序：RECOMMEND > NEUTRAL > WATCH > REJECT
   - NEUTRAL 决策不写 `alpha_source`，不写 `position`，position_size=None
   - reason 字段写 "数据不足" + 列出哪些 Agent 报 NEUTRAL
   - 与 _apply_soft_veto_override 关系：SOFT_VETO 是"有数据有分歧"→ WATCH；NEUTRAL 是"没数据"→ NEUTRAL（更高 rank，因为 WATCH 至少有数据）
```

### v2 §回滚决策依据

| 维度 | v1（10 席） | v2（4 席） |
|---|---|---|
| 圆桌席数 | 10 + 1 moderator | **4 + 1 moderator**（用户拍板不扩） |
| pre_moderator 节点 | 新加 LangGraph 节点 | **复用 system_agent 现有机制**（评审修订） |
| ROUNDTABLE_RULES | 13-16 共 4 条 | **13-20 共 8 条**（+ 17-20） |
| FORCE_WATCH 触发 | industry_quality ∧ hot_money 具体规则 | **any extreme ∧ 圆桌反向**（抽象） |
| NEUTRAL 枚举 | 未涉及 | **新增**（与 ADR-0011 联动） |
| contradiction_detector | 8 pattern 围绕 M/E/A/B | **重写**为 6 pattern 围绕 H/P/U/R |
| fixture 框架 | 未涉及 | **新建** 4 case（W3 前） |
