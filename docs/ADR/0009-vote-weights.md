# ADR-0009: 圆桌加权投票权重 — v2 diff

<!--
本文件是 v1 → v2 的 diff（不重写全文）。
v1 状态：草案（6492 字节）
v2 状态：草案（修订）
v2 触发：评审子 agent 在 review-round-2 中指出 v1 是 10 席版本（总权重 17.5），新方案 4 席（总权重 5.5），所有数值和阈值必须重算
v1 全文路径：docs/ADR/0009-vote-weights.md（v1 行号 1-126）
-->

- **状态**：接受
- **实施状态**：P0 已落地 2026-08-01（issue 0001 — DecisionType 4 态 + SystemDecision 字段 + _DECISION_RANK + config 开关 + Agent spec；vote_aggregator.aggregate_with_neutral_check 待 issue 0005 S4）
- **日期**：2026-08-01
- **决策者**：Mavis / 评审子 agent / 项目负责人
- **Supersedes**：ADR-0009 v1（v1 行 36-41 量化指标是 10 席版，行 53-55 决策映射 ±3.5 是基于 17.5 总权重）

---

## v1 → v2 diff 清单

### 改动 1：§量化指标 - 默认权重（v1 行 35-41）— **整段重写**

```diff
  - **量化指标**：
  - 默认权重（草案）：
-   - `risk=1.5`（veto 走硬通道，软权重 1.5）
-   - `industry_quality=2.5`、`etf_microstructure=2.5`
-   - `analysis=2.0`、`backtest=2.0`
-   - `market=1.5`、`event=1.5`、`policy=1.5`、`unlock=1.5`
-   - `hot_money=1.0`
-   - `system=0.0`（不投票，只裁定）
- - 总权重 = 17.5；通过阈值 = 0.60 × 17.5 = 10.5（看多/看空分数加权和）
+ - 默认权重（v2 — 4 席版）：
+   - `risk=1.5`（veto 走硬通道 `check_etf_execution`，软权重 1.5）
+   - `policy=1.5`、`unlock=1.5`
+   - `hot_money=1.0`（最低，理由：游资信号噪音大、易反转）
+   - `system=0.0`（不投票，只裁定）
+ - 总权重 = 5.5（4 席 sum）
+ - 通过阈值 = ±0.20 标准化 × 总权重 = ±1.1（看多/看空分数加权和）
+ - Round 1 的 market / event / analysis / backtest / industry_quality / etf_microstructure **不参与投票**，只作为前序 evidence 写 tier2_data
```

**理由**：v1 写 10 席权重（risk=1.5 + industry_quality=2.5 + etf_microstructure=2.5 + analysis=2.0 + backtest=2.0 + market=1.5 + event=1.5 + policy=1.5 + unlock=1.5 + hot_money=1.0 = 17.5），新方案用户拍板"圆桌 4 席不扩 + industry_quality/etf_microstructure 在 Round 1 不进圆桌"，所有 v1 数字全部作废。

### 改动 2：§决策 1 决策映射（v1 行 48-56）— **整段重写**

```diff
  1. **软加权层**（vote_aggregator.py）：
     - 每 Agent 输出 `stance ∈ {upgrade, neutral, downgrade}` + `confidence ∈ [0,1]`
     - stance_score 映射：`upgrade=+1`, `neutral=0`, `downgrade=-1`
     - 单 Agent 贡献 = `weight × stance_score × confidence`
     - 总分 = Σ 贡献 ∈ [-总权重, +总权重] = [-17.5, +17.5]
+    - 总分 = Σ 贡献 ∈ [-总权重, +总权重] = **[-5.5, +5.5]**
     - 决策映射：
-      - `总分 ≥ +3.5`（+0.20 标准化）→ 可升 RECOMMEND（前提：consensus_pct ≥ 0.60 + pre_moderator 没 veto）
-      - `总分 ≤ -3.5` → REJECT
-      - `中间` → WATCH
+      - `总分 ≥ +1.1`（+0.20 标准化 × 5.5）→ 可升 RECOMMEND（前提：consensus_pct ≥ 0.60 + pre-check 没 HARD_VETO）
+      - `总分 ≤ -1.1` → REJECT
+      - `-1.1 < 总分 < +1.1` → WATCH
+      - **数据不足触发 NEUTRAL**（与 ADR-0008 V3 规则 18 + ADR-0011 联动，覆盖上述分数映射）
     - 标准化：分数 ÷ 总权重 → [-1, +1]，方便跨批次比较
```

### 改动 3：§决策 2 硬通道分离（v1 行 58-62）— **保留 + 修订预触发位置**

```diff
  2. **硬通道分离**（与 ADR-0008 联动）：
     - risk 的 `downgrade/veto` 走 `check_etf_execution` 的 hard_veto 路径，**不进加权**
-    - pre_moderator 节点先跑硬风控，hard_veto 直接终止（见 ADR-0008 §决策 5）
+    - pre-check 步骤在 sa_round2_judge 之前跑 `check_etf_execution`（见 ADR-0008 v2 §决策 5：复用 system_agent 现有 `_apply_hard_veto_override`）
+    - HARD_VETO → 立即写 `termination_reason=risk_veto`、SystemDecision.decision=REJECT、跳过 Round 2
+    - SOFT_VETO → 写进 `risk_check_2`、risk Verdict=SOFT_VETO，进 Round 2 但 vote_aggregator 必入 top_contributors
     - risk 软 veto 进加权，但 weight=1.5（不是 3.0）
     - 这样：硬底线由代码守住（不可覆盖），软分歧由加权投票处理（可解释）
```

### 改动 4：§决策 4 权重可配置（v1 行 64-67）— **保留**

不变。

### 改动 5：§决策 5 System Agent 改造（v1 行 73-75）— **追加 NEUTRAL 路径**

```diff
  5. **System Agent 改造**：
     - 不再让 LLM 自己综合；改为调 `vote_aggregator.aggregate(stance_list)` 拿 `weighted_score + decision + top_contributors`
     - LLM 只负责把聚合结果翻译成自然语言 reasoning
+    - v2 追加：NEUTRAL 决策不走 LLM 综合，直接 `decision=NEUTRAL, position=None, alpha_source=[], reasoning="数据不足, 列出 NEUTRAL 来源 Agent"`
+    - v2 追加：soft veto 单票压不过 3 看多时，LLM 的 reasoning 翻译**必须 verbatim 列出**该 veto 原因（与 ADR-0008 V3 规则 17 联动）
```

### 改动 6：§替代方案 A risk=3.0（v1 行 79-82）— **保留 + 加 4 席版注释**

```diff
  - **A. risk=3.0**（原提案 P0-4，被否决）：
-   - 5 看多（5×2.0=10）压不过 1 risk=3.0
+   - 10 席版：5 看多（5×2.0=10）压不过 1 risk=3.0
+   - 4 席版（v2 注释）：3 看多（hot_money 1.0 + policy 1.5 + unlock 1.5）= 3.5 + confidence → 高 confidence 4.0 仍 > 3.0
+   - 结论：4 席版 risk=3.0 也能被 3 看多压过（4.0 > 3.0）→ 但仍用 1.5 软层
     - 反方（industry_quality 极端高位）永不能否决 risk-pass 标的
     - 等于"risk 单点独裁"，违反"软分歧由投票处理"原则
```

### 改动 7：§影响 - 监控指标（v1 行 112-115）— **追加 3 条**

```diff
  - **监控指标**：
    - `vote_aggregator.score_distribution`（看是否集中在中性）
    - `vote_aggregator.disagreement_top_contributors`（最常见的反方来源）
    - `vote_aggregator.decision_count`（RECOMMEND/WATCH/REJECT 占比）
    - `vote_aggregator.override_count`（人工 override 投票结果的次数，用于校准权重）
+   - `vote_aggregator.neutral_decision_rate`（NEUTRAL 决策占比，期望 < 10%，过高说明数据降级太多需要校准）
+   - `vote_aggregator.soft_veto_overridden_count`（soft veto 压不过时被覆盖的次数）
+   - `vote_aggregator.weighted_score_distribution` P50/P95（看投票极化程度，±0.20 阈值应能覆盖 ~80% 决策）
```

### 改动 8：§影响 - 同步更新（v1 行 105-110）— **追加**

```diff
  - **同步更新**：
    - `CHANGELOG.md` 加 `feat(roundtable): 加权投票（risk=1.5, 硬通道分离, 标准化 [-1,+1]）`
    - `AGENTS.md` §3.4 引用本 ADR
    - 新建 `docs/research/decision-rubric.md` 列出所有权重 + 通过阈值的来源 / 校准方式
    - 新建 `tests/test_vote_aggregator.py`
+   - `tests/test_vote_aggregator.py` 覆盖（v2 扩展）：
+     - 边界：weighted_score = ±1.1 边界
+     - 加权：4 席 hot_money 1.0 + policy 1.5 + unlock 1.5 + risk 1.5 = 5.5
+     - 硬通道短路：risk HARD_VETO 不进加权
+     - 配置 override：env ATA_VOTE_WEIGHTS__hot_money=2.0
+     - stance_score 映射：upgrade=+1, neutral=0, downgrade=-1
+     - 标准化：score ÷ 5.5 → [-1, +1]
+     - 空输入：返回 NEUTRAL（v2 新增）
+     - 全 downgrade：返回 REJECT
+     - 3 看多 + 1 SOFT_VETO 看空：返回 RECOMMEND + top_contributors 必含 SOFT_VETO Agent（与 0008 V3 规则 17 联动）
+     - NEUTRAL 触发：任一 Agent stance=NEUTRAL ∧ data_status=insufficient → 决策=NEUTRAL，跳过加权
```

### 改动 9：§影响 - Agent spec 更新（v1 行 110）— **保留 + 修订**

```diff
  - **Agent spec 更新**：所有 10 个投票 Agent 的 spec 加 `weight: float` 字段（v2 spec 加 v3 section）
+ - **Agent spec 更新（v2 修订）**：
+   - 4 席圆桌 Agent 的 spec 加 `weight: float` 字段：hot_money=1.0 / policy=1.5 / unlock=1.5 / risk=1.5
+   - 其他 6 个 Round 1 Agent（market / event / analysis / backtest / industry_quality / etf_microstructure）**不加** weight 字段（不投票）
+   - system Agent 加 `vote_aggregator_invoke: bool = True` 字段
+   - memory Agent 加 `skip_attribution_on_neutral: bool = True` 字段
```

### 改动 10：v2 新增章节 §决策 6 NEUTRAL 优先路径

```
6. **NEUTRAL 优先路径（v2 新增，与 ADR-0011 联动）**：
   - 触发条件：Round 1 6 Agent 里任一 Agent stance=NEUTRAL ∧ data_status=insufficient
   - **优先于**软加权映射（决策 1 阈值 ±1.1）
   - SystemDecision 决策流程：
     a) NEUTRAL 触发 → decision=NEUTRAL（rank 在 WATCH 之上）
     b) 否则 → 按决策 1 阈值映射
     c) HARD_VETO → decision=REJECT（最优先，跳过 a/b）
   - vote_aggregator 实现：新增 `aggregate_with_neutral_check(stance_list, tier2_data)` 函数
   - 返回 dataclass：
     ```
     @dataclass
     class AggregateResult:
         weighted_score: float       # [-5.5, +5.5]
         normalized_score: float     # [-1, +1]
         consensus_pct: float        # [0, 1] 排除 NEUTRAL 后
         decision: DecisionType      # RECOMMEND / WATCH / REJECT / NEUTRAL
         top_contributors: list[dict]
         veto_sources: list[dict]    # 所有 SOFT_VETO / HARD_VETO Agent 必入
         neutral_sources: list[str]  # 所有 NEUTRAL 来源 Agent key
     ```
```

### 改动 11：v2 新增章节 §校准公式修订

```diff
  ## 后续校准

  权重初值是评审 agent 拍脑袋给的。**上线 30 日后**用 `memory_agent.signal_attribution` 收集 hit rate，按以下公式做权重校准：

  ```
  new_weight[agent] = old_weight[agent] × (1 + α × (hit_rate[agent] - baseline_hit_rate))
  ```

  - α = 0.3（校准速率，避免权重跳变）
  - baseline_hit_rate = 全局 30 日 hit rate 中位数
  - 校准后写 ADR-0009.1（修订版）
+ - **v2 校准修订**：
+   - NEUTRAL 决策不计入校准（理由：NEUTRAL = "没数据"不是"信号"，无 hit rate）
+   - baseline_hit_rate 计算排除 NEUTRAL 决策
+   - 校准生效后**不能**让单 Agent 权重 > 总权重 × 0.5（即不能 > 2.75）；超过时回写 ADR-0009.1 申请人工拍板
+   - 4 席版 α 调到 0.2（4 席比 10 席少，权重跳变更敏感）
```

---

## v2 不变的章节（v1 完整保留）

- §上下文 当前问题 1-4（行 16-19）— 都成立
- §受影响模块（行 22-26）— vote_aggregator.py / specs.py / config.py / system_agent.py / schemas.py
- §涉及的规约（行 29-31）
- §决策 3 权重可配置（行 64-67）— env override 机制不变
- §决策 4 可解释性输出（行 70-71）— top_contributors 字段保留
- §替代方案 B / C / D（行 83-89）— 不变
- §影响 正面/负面（行 95-100）

---

## v2 回滚决策依据

| 维度 | v1（10 席） | v2（4 席） |
|---|---|---|
| 总权重 | 17.5 | **5.5** |
| 默认权重数 | 10 | **4** |
| 通过阈值 | ±3.5 | **±1.1** |
| 加权 Agent | 10 个圆桌 | **4 个圆桌**（market/event/analysis/backtest/industry_quality/etf_microstructure 在 Round 1 不投票） |
| NEUTRAL 路径 | 未涉及 | **新增决策 6** |
| soft veto 必入 top_contributors | 未涉及 | **新增**（与 0008 V3 规则 17 联动） |
| 校准 α | 0.3 | **0.2**（4 席少，权重跳变更敏感） |
| 校准排除 NEUTRAL | 未涉及 | **是** |
