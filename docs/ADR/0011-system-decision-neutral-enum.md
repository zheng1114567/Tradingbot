# ADR-0011: SystemDecision 加 NEUTRAL 枚举（数据不足语义）

- **状态**：接受
- **实施状态**：P0 已落地 2026-08-01（issue 0001 — DecisionType 4 态 + SystemDecision 字段 + _DECISION_RANK + config 开关 + Agent spec；vote_aggregator.aggregate_with_neutral_check + memory_agent skip_attribution 待 issue 0005 S4）
- **日期**：2026-08-01
- **决策者**：Mavis / 评审子 agent / 项目负责人
- **联动 ADR**：ADR-0008 v2（V3 规则 18-20）+ ADR-0009 v2（决策 6）

## 上下文

### 当前问题
1. `SystemDecision.decision ∈ {RECOMMEND, WATCH, REJECT}` 是 3 态语义（`agents/schemas.py:171`）
2. 当前**没有**"数据不足"的明确表达 — 缺数据时降级到 WATCH（`system_agent.py:_apply_soft_veto_override`），但 WATCH 和"有数据但矛盾"是**两种完全不同的语义**：
   - WATCH + 有数据 = 分析师看完后说"再看看"（信号价值低但有）
   - WATCH + 无数据 = 分析师说"没东西可看"（**无信号价值**）
3. 评审中暴露的具体问题：
   - industry_quality 申万 mapping 缺失 → 当前会输出 stance=neutral 但 decision=WATCH，**前端用户无法区分"看淡"和"没数据"**
   - policy / unlock Agent 是 placeholder（`a_share_signals.py`）→ 当前 stance=neutral 但会进加权投票，**拉低 weighted_score 但仍可能升 RECOMMEND**（噪声）
   - 5 年 PE 分位历史 akshare 拿不到 → 必须降级为 1-2 年分位，但降级后**应该**报"NEUTRAL（数据维度降级）"而不是"低分"

### 受影响模块
- `src/advanced_trading_agent/agents/schemas.py` — `DecisionType` 加 `NEUTRAL` + `SystemDecision` 字段调整
- `src/advanced_trading_agent/agents/system_agent.py` — `_apply_soft_assessment_override` 增加 NEUTRAL 路径 + `_DECISION_RANK` 字典加 NEUTRAL
- `src/advanced_trading_agent/agents/report_agent.py` — `FinalReport.to_markdown` + 渲染支持 NEUTRAL
- `src/advanced_trading_agent/agents/specs.py` — system Agent spec 加 NEUTRAL 行为约束 + memory Agent spec 加 `skip_attribution_on_neutral`
- `src/advanced_trading_agent/roundtable/vote_aggregator.py`（新建）— `aggregate_with_neutral_check` 函数
- `src/advanced_trading_agent/pipeline.py` — SystemDecision 构造点（行 609 附近）+ 落盘 JSON
- `src/advanced_trading_agent/web/static/console.js` — round-seat 渲染 + final report UI 支持 NEUTRAL
- `src/advanced_trading_agent/strategy_rules.py` — rubric_thresholds 加 `neutral_floor=0`
- `src/advanced_trading_agent/agents/memory_agent.py` — signal_attribution 跳过 NEUTRAL
- `tests/fixtures/roundtable_neutral_insufficient.json`（新建）
- `tests/test_system_agent_helpers.py` — 加 NEUTRAL 路径测试

### 涉及的规约
- [AGENTS.md §3.1 硬风控不可覆盖](../../AGENTS.md) — NEUTRAL 不是风控，是信号缺失
- [AGENTS.md §3.4 圆桌规则](../../AGENTS.md) — 强化规则 3 "数据不足"具体化
- [AGENTS.md §3.6 配置分层](../../AGENTS.md) — NEUTRAL 触发阈值走 config
- ADR-0008 v2 §V3 规则 18-20（数据不足 → NEUTRAL / CONSENSUS 排除 / 归因跳过）
- ADR-0009 v2 §决策 6（NEUTRAL 优先路径）

### 量化指标
- NEUTRAL 决策占比期望：< 10%（过高说明数据降级太多 / 数据源接入不全）
- 触发条件：Round 1 6 Agent 里**任一** stance=NEUTRAL ∧ data_status=insufficient
- rank 顺序：RECOMMEND > **NEUTRAL** > WATCH > REJECT（NEUTRAL 在 WATCH 之上，理由：WATCH 至少有数据）

## 决策

**采用"4 态 SystemDecision + NEUTRAL 优先路径 + 归因跳过"三层机制：**

### 1. DecisionType 加 NEUTRAL 枚举

```python
# src/advanced_trading_agent/agents/schemas.py
class DecisionType(str, Enum):
    """系统最终决策类型（v2 — 加 NEUTRAL）"""
    RECOMMEND = "推荐"      # 看多 + 风险通过
    NEUTRAL = "中性"        # 数据不足（v2 新增）
    WATCH = "观察"          # 有数据 + 矛盾 / 信号弱
    REJECT = "拒绝"         # 风险硬否决
```

### 2. _DECISION_RANK 加 NEUTRAL

```python
# src/advanced_trading_agent/agents/system_agent.py
_DECISION_RANK = {
    DecisionType.RECOMMEND: 3,
    DecisionType.NEUTRAL: 2,    # v2 新增
    DecisionType.WATCH: 1,
    DecisionType.REJECT: 0,
}
```

**NEUTRAL 在 WATCH 之上**的语义：WATCH 至少有数据（只是信号弱），NEUTRAL 是"没数据" → 在 WATCH 之上是给用户**更强的提示"不要交易"**，因为既没数据又给了"再看看"的混淆信号会让人误以为"还有机会"。

### 3. SystemDecision 字段调整

```python
class SystemDecision(BaseModel):
    decision: DecisionType = Field(description="推荐/中性/观察/拒绝")
    # ... 其他字段不变
    position: float | None = Field(default=None, ge=0, le=1, description="建议仓位")
    # v2 新增：
    neutral_sources: list[str] = Field(
        default_factory=list,
        description="导致 NEUTRAL 的 Agent key 列表（如 ['industry_quality', 'policy']）"
    )
    data_dimensions_degraded: list[str] = Field(
        default_factory=list,
        description="降级的数据维度（如 ['申万 5 年 PE 分位', 'policy 政策原文']）"
    )
    # v2 修订：NEUTRAL 决策时 position=None（强制，不写 0）
```

### 4. NEUTRAL 触发条件（vote_aggregator 实现）

```python
# src/advanced_trading_agent/roundtable/vote_aggregator.py
def aggregate_with_neutral_check(
    stance_list: list[AgentStance],
    tier2_data: dict,
    *,
    weights: dict[str, float],
    min_consensus_pct: float = 0.60,
) -> AggregateResult:
    """vote_aggregator v2 — 加 NEUTRAL 优先路径"""
    
    # Step 1: NEUTRAL 检查（最优先，跳过加权）
    neutral_sources = []
    data_dimensions_degraded = []
    for stance in stance_list:
        if stance.pressure == "neutral":
            # 读 data_status
            data_status = _get_data_status(tier2_data, stance.agent)
            if data_status == "insufficient":
                neutral_sources.append(stance.agent)
                data_dimensions_degraded.append(...)
    
    if neutral_sources:
        return AggregateResult(
            weighted_score=0.0,
            normalized_score=0.0,
            consensus_pct=0.0,  # NEUTRAL 不参与 consensus
            decision=DecisionType.NEUTRAL,
            top_contributors=[],
            veto_sources=[],
            neutral_sources=neutral_sources,
            data_dimensions_degraded=data_dimensions_degraded,
        )
    
    # Step 2: 正常加权（4 席 sum 5.5）
    ...
```

### 5. NEUTRAL 不入归因桶（memory_agent 改造）

```python
# src/advanced_trading_agent/agents/memory_agent.py
def store_decision(self, ticker, trade_date, decision):
    # v2 修订：NEUTRAL 决策不更新 signal_attribution
    if decision.decision == DecisionType.NEUTRAL:
        logger.info(
            "memory_agent: skip signal_attribution for NEUTRAL decision %s/%s",
            ticker, trade_date
        )
        # 只记 event（用于统计 NEUTRAL 占比）
        self._store_event({
            "ticker": ticker,
            "trade_date": trade_date,
            "decision": "NEUTRAL",
            "neutral_sources": decision.neutral_sources,
            "ts": datetime.now().isoformat(),
        })
        return  # 早返，不更新 hit rate
    # ... 原有 RECOMMEND/WATCH/REJECT 路径不变
```

### 6. config 加 neutral 触发配置

```python
# src/advanced_trading_agent/config.py
return {
    # ... 现有 config
    "roundtable_config": {
        "roundtable_max_rounds": 3,                    # ADR-0008 v2
        "roundtable_min_consensus_pct": 0.60,          # ADR-0008 v2
        "roundtable_neutral_priority": True,           # v2 新增：NEUTRAL 优先于加权
        "neutral_skip_attribution": True,              # v2 新增：NEUTRAL 跳过归因
    },
    "decision_rubric": {
        "recommend_min_total": 9,         # 现状
        "watch_below_total": 9,           # 现状
        "reject_on_risk_score": 0,        # 现状
        "neutral_floor": 0,               # v2 新增：data 不足时 floor=NEUTRAL
    },
}
```

### 7. ROUNDTABLE_RULES V3 规则 18-20（与 ADR-0008 v2 联动）

```
18. DATA_INSUFFICIENT_NEUTRAL: data_status=insufficient ∧ 任何 Round 1 Agent stance=NEUTRAL 
    → SystemDecision.decision 强制 NEUTRAL
    → position=None（不是 0）
    → reasoning 必写"数据不足" + 列出 NEUTRAL 来源 Agent key
    
19. CONSENSUS_EXCLUDE_NEUTRAL: MIN_CONSENSUS_PCT 计算分子分母**都排除** NEUTRAL Agent
    例：4 席 2 看多 1 看空 1 NEUTRAL → 分子 2 / 分母 3 = 0.67 ≥ 0.60 ✓
    
20. NEUTRAL_NO_ATTRIBUTION: NEUTRAL 决策**不入** memory_agent.signal_attribution 桶
    理由：NEUTRAL = "没数据"不是"信号"，归因无意义
```

### 8. ROUNDTABLE_RULES V3 规则 21（v2 追加，与 memory 归因联动）

```
21. NEUTRAL_FLOOR: rubric_floor 计算时，data_quality_report.score < 0.3 → 
    recommendation_floor=NEUTRAL（覆盖现有 WATCH floor）
```

## 替代方案

- **A. 维持 3 态，NEUTRAL 走 WATCH + 显式 reason**（被否决）：
  - 缺点：reasoning 字段会被 NEUTRAL 噪声淹没，前端 UI 难区分
  - 缺点：memory_agent 归因桶会受污染（NEUTRAL 当作"低分 WATCH"算 hit rate）
  - 缺点：rubric_floor 无法表达"数据不足"语义

- **B. NEUTRAL = WATCH 合并，rank 相同**（被否决）：
  - 缺点：合并后 rank 顺序 = RECOMMEND > WATCH=NEUTRAL > REJECT，丢失"NEUTRAL 比 WATCH 更强提示"语义
  - 缺点：前端 UI 还是得在 reason 字段做特殊处理才能区分

- **C. NEUTRAL 加枚举但 rank 最低**（被否决）：
  - 缺点：NEUTRAL 比 REJECT 弱，但 REJECT 是"硬否决"比"数据不足"更应优先 → 矛盾
  - 缺点：rubric_floor 顺序混乱

- **D. NEUTRAL 只在 4 席版加，10 席版不加**（被否决 — 因为 10 席版已撤销）

## 影响

- **正面**：
  - 决策语义清晰：RECOMMEND（看多）/ NEUTRAL（没数据）/ WATCH（看淡）/ REJECT（硬拒）
  - 前端 UI 可直接按 enum 渲染不同颜色（RECOMMEND=绿 / NEUTRAL=灰 / WATCH=黄 / REJECT=红）
  - memory_agent 归因桶纯净，30 日校准不被 NEUTRAL 噪声污染
  - 配合 5 年 PE 分位降级，让用户**明确知道**"我们因为数据深度降级所以这次不出信号"而不是"WATCH 一下吧"

- **负面**：
  - `DecisionType` 加枚举 → 现有调用 `if decision == WATCH` 等的代码要新增 NEUTRAL 分支
  - `SystemDecision.position` 在 NEUTRAL 时强制 None → 现有 position=0 假设要改
  - `FinalReport.to_markdown` 渲染要支持 4 态
  - 现有历史报告（JSONL）decision 字段是 3 态，加 NEUTRAL 后**老报告不破坏**（NEUTRAL 是新值，retro-compat OK）

- **回滚成本**：
  - 删 `DecisionType.NEUTRAL` + `_DECISION_RANK` 字典 NEUTRAL 项
  - 还原 `vote_aggregator.aggregate_with_neutral_check` → `aggregate`（不检查 NEUTRAL）
  - 还原 `memory_agent.store_decision` NEUTRAL 早返
  - 还原 ROUNDTABLE_RULES 18-21
  - **回滚成本 = 1-2 小时**（新代码路径，删除即可）

- **同步更新**：
  - `CHANGELOG.md` 加 `feat(decision): SystemDecision 加 NEUTRAL 枚举（数据不足语义）`
  - `AGENTS.md` §3.4 引用本 ADR
  - `harness/contracts/prompt_checklist.md` 加 "NEUTRAL 决策 checklist"
  - `agents/specs.py` system Agent spec 加 `NEUTRAL 决策 → reasoning 必写 data_status 来源`
  - `agents/specs.py` memory Agent spec 加 `NEUTRAL 决策 → 跳过 signal_attribution`
  - `tests/test_system_agent_helpers.py` 加 NEUTRAL 路径
  - `tests/fixtures/roundtable_neutral_insufficient.json`（fixture #3 from review-round-2）

- **Agent spec 更新**：
  - system Agent：output_contract 加 "NEUTRAL 决策 → reasoning 必写 data_status 来源 + position=None + alpha_source=[]"
  - memory Agent：output_contract 加 "NEUTRAL 决策 → 跳过 signal_attribution + 仅记 event"
  - 所有 4 席圆桌 Agent：boundary_rules 加 "data_status=insufficient 时 stance 报 NEUTRAL"

- **监控指标**：
  - `decision.neutral_count`（每日 NEUTRAL 决策数）
  - `decision.neutral_rate`（NEUTRAL 占比，期望 < 10%）
  - `decision.neutral_sources_distribution`（哪些 Agent 触发 NEUTRAL 最多 → 数据接入优先级）
  - `memory_agent.attribution_skip_count`（NEUTRAL 跳过的归因数）

## 风险

- **R1**：前端 UI 现有 3 态渲染（绿/黄/红）要改 4 态（绿/灰/黄/红），CSS 调整 + 现有用户习惯冲击
- **R2**：NEUTRAL 决策时 position=None ≠ 0，撮合层（`execution/matcher.py`）要兼容 None
- **R3**：rubric_floor 现有逻辑只输出 WATCH/REJECT/RECOMMEND，NEUTRAL floor 接入要测 ≥3 个 case
- **R4**：memory_agent 只记 event 不归因 → NEUTRAL 决策**永远不进 hit rate** → 30 日后 baseline_hit_rate 计算要排除 NEUTRAL 决策（不能简单按"非 NEUTRAL 数"算）
