# ADR-0018: AutoGen 圆桌 agent 升级为 Plan-then-Execute + Moderator 介入

| 字段     | 值                                                                                                |
| -------- | ------------------------------------------------------------------------------------------------- |
| 状态     | Accepted                                                                                          |
| 日期     | 2026-08-XX                                                                                        |
| 决策者   | 用户 (brainstorming session)                                                                      |
| 影响范围 | `roundtable/base_autogen_roundtable.py` / `roundtable/{market_hotspot,etf_watchlist}_autogen.py` |
| 关联     | AGENTS.md §3.4 圆桌规则; ADR-0009 v2 (4 席圆桌); ADR-0011 §决策 4; code-audit-2026-08-05 §12     |

## 1. 背景

AutoGen 圆桌 (`_run_market_hotspot_roundtable` / `ETFWatchlistAutoGenRoundtable` /
`SectorETFTradingSystem`) 是项目核心实时流式决策路径, 但当前 4 角色 prompt **硬编码**
在 `etf_watchlist_autogen.py:253-289`, 没有思考模板, Moderator 不追问, 直接 RoundRobin 单轮收齐。
两个核心问题:

1. **思考模板缺失** — 每个 agent 没有"分步思考"指引, LLM 自由发挥, 输出不一致不可比。
2. **Moderator 不追问** — 第一轮发言直接进入裁定, 矛盾没被识别 / 追问, 决策精度受限。

`rg "get_agent_skill" src/advanced_trading_agent/roundtable/` 零命中, 进一步证明 prompt 与现有
spec 注册表 (`agents/specs.py`) 完全解耦 — 圆桌 prompt 是孤立硬编码。

## 2. 决策

把 AutoGen 圆桌的 4 角色 (Market / Event / Analysis / Risk) + Moderator 从**硬编码 prompt + 单轮 RoundRobin**
升级为 **Plan-then-Execute 双轮 + Moderator 介入 + GraphFlow 拓扑**, 每角色独立 skill 文件。

### 2.1 思考模式: 角色特定 (D 选项)

每个 agent 有专属 thinking_template (5 步 / 5 步 / 5 步 / 3 步):

| Agent | 思考模板 | 步数 | 业务含义 |
|---|---|---|---|
| Market | 资金面 5 步 | 5 | 情绪 → 资金 → 轮动 → 涨跌停 → 评分 |
| Event | 事件链 5 步 | 5 | 实体映射 → 收入暴露 → 传导 → 已定价 → 证伪 |
| Analysis | 因子链 5 步 | 5 | 动量 → 估值 → 拥挤 → 数据质量 → 综合 |
| Risk | 风控 3 步 | 3 | 流动性 → 估值分位 → 政策反向 |
| Moderator | 整合 + 提问 + 裁定 | 3 | 4 报告 → 矛盾识别 → 针对性提问 → JSON 裁定 |

### 2.2 双轮编排 (B 结构)

- **第一轮**: 各 agent 按 `thinking_template` + `report_template` 输出完整报告 (含数字 + 评分)
- **Moderator 提问**: 基于 4 份报告, 每 agent 1 个针对性提问 (引用具体数字, 指出矛盾, 要求数据回答)
- **第二轮**: 各 agent 用 `respond_template` 回应提问 (修正 / 补充 / 澄清)
- **Moderator 裁定**: 输出 Markdown (人读) + JSON 嵌入 (机读)

### 2.3 拓扑: GraphFlow (替代 RoundRobinGroupChat)

`autogen-agentchat==0.7.5` 已装, GraphFlow + DiGraphBuilder 直接可用, **无需更新依赖**。

```
START → Market.report → Event.report → Analysis.report → Risk.report
                                                            ↓
                                              Moderator.questions
                                                            ↓
                          Market.respond → Event.respond → Analysis.respond → Risk.respond
                                                                                ↓
                                                                    Moderator.finalize
                                                                                ↓
                                                                                END
```

**同一个 agent 对象在两轮里复用**: `AssistantAgent` create 一次, 但 system_message 同时包含
"第一轮出报告" + "第二轮回应提问" 两套指令, LLM 根据上下文判断当前轮次。

### 2.4 结构化终止 (替代文本标记)

三层终止条件, 任意一个触发即终止:

1. **结构化 JSON 终止** (`_is_moderator_final_json`):
   - source == "Moderator"
   - content 含 `"final_decision"` 和 `"pressure"` 字段的合法 JSON
2. **max_turns 终止**: 消息数 ≥ 20 (双轮 + Moderator + 余量)
3. **(备用) 文本标记**: 任何消息含 "FINAL_DECISION:" (向后兼容)

### 2.5 双格式输出 (Markdown + JSON)

Moderator `finalize_template` 输出双格式:

```markdown
# 板块圆桌裁定: <板块名>

**最终决策**: <WATCH|RECOMMEND|REJECT>
**压力**: <upgrade|neutral|downgrade>
**理由**: <一句话>

## 4 Agent 立场
| Agent | 评分 | 立场 | 核心论点 |
| ... | ... | ... | ... |

<details><summary>展开完整对话</summary>...</details>

---
```json
{"final_decision": "...", "pressure": "...", "scores": {...}, "reason": "..."}
```
```

`BaseRoundtableResult` 加 3 个字段: `termination_kind` / `termination_detail` / `termination_source`。
前端 markdown 渲染 + JSON 解析并存。

### 2.6 Fallback: GraphFlow 失败 → RoundRobin 单轮

```python
async def run_with_fallback(self, task):
    try:
        # 主路径 GraphFlow
        result = await self._build_graph_flow().run(task=task)
        if not self._is_moderator_final_json(result.messages):
            raise ModeratorIncompleteError(...)
        return self._wrap_result(result, kind="moderator_final", ...)
    except (ModeratorIncompleteError, TimeoutError) as e:
        # 降级 RoundRobin 单轮
        result = await RoundRobinGroupChat(...).run(task=task)
        return self._wrap_result(result, kind="fallback", detail=f"GraphFlow 失败: {e}")
    except Exception as e:
        return BaseRoundtableResult(kind="error", detail=f"{type(e).__name__}: {e}", ...)
```

`termination_kind` 4 种: `moderator_final` / `max_turns` / `fallback` / `error`。

## 3. 文件结构

```
src/advanced_trading_agent/roundtable/
├── skills/                          ← 新建子包
│   ├── __init__.py                  ← get_skill(role) -> RoundtableSkill
│   ├── base.py                      ← RoundtableSkill dataclass
│   ├── market.py                    ← MARKET_SKILL (v1.0.0)
│   ├── event.py                     ← EVENT_SKILL
│   ├── analysis.py                  ← ANALYSIS_SKILL
│   ├── risk.py                      ← RISK_SKILL
│   └── moderator.py                 ← MODERATOR_SKILL (含 integrate/question/finalize 三模板)
├── base_autogen_roundtable.py       ← 改造: 加 _build_graph_flow + 终止 + fallback + 双格式
├── market_hotspot_autogen.py        ← _build_agents 改为从 skills/ 拼 system_message
├── etf_watchlist_autogen.py         ← 同上
└── sector_qa.py                     ← 不动 (deterministic 路径)

tests/
├── test_roundtable_skills.py        ← 新建: 5 个 skill 字段完整性
├── test_graph_flow_topology.py      ← 新建: DiGraphBuilder 拓扑
├── test_structured_termination.py   ← 新建: _is_moderator_final_json
├── test_roundtable_fallback.py      ← 新建: GraphFlow → RoundRobin 降级
└── test_roundtable_dual_format.py   ← 新建: Markdown + JSON 双输出
```

## 4. RoundtableSkill dataclass

```python
@dataclass(frozen=True)
class RoundtableSkill:
    key: str                                  # "market" / "event" / ...
    display_name: str
    version: str = "1.0.0"                    # 新文件 1.0.0 起
    
    # 沿用 6 段契约 (与 AgentSkillSpec 一致语义)
    role_contract: str = ""
    input_contract: str = ""
    output_contract: str = ""
    boundary_rules: tuple[str, ...] = ()
    failure_modes: tuple[str, ...] = ()
    reject_phrases: tuple[str, ...] = ()
    few_shot_examples: tuple[str, ...] = ()
    
    # 角色特定思考 (D 选项)
    thinking_template: str = ""               # "资金面 5 步: 情绪→资金→..."
    
    # 双轮字段
    report_template: str = ""                 # 第一轮: 输出报告
    respond_template: str = ""                # 第二轮: 回应 Moderator 提问
    moderator_question_style: str = ""        # Moderator 针对该角色怎么提问
    
    # Moderator 专用
    integrate_template: str = ""
    question_template: str = ""
    finalize_template: str = ""
    output_schema: str = ""                   # "ModeratorOutput"
```

**与 AgentSkillSpec 不继承**: 独立 dataclass (避免 weight / version / 字段语义混淆)。

## 5. 与现有 specs.py / 删路径 A PR 的关系

- `agents/specs.py` 10 keys (risk/hot_money/policy/unlock/system/memory/report/approval/
  industry_quality/etf_microstructure) 全部由 PR-B ~ E 删除 (路径 A 死代码 + scoring_rubric)。
- `roundtable/skills/` 5 个 skill 与 specs.py **完全独立**, 0 交叉。
- 当前分支 `refactor/remove-ticker-path` (PR-A 已 commit) 与 `refactor/roundtable-plan-execute`
  (本 ADR) 并行推进, 完成后合并到 main。

## 6. 实施步骤 (5 PR)

```
PR-1  新建 roundtable/skills/ 子包 + 5 个 skill 文件 + tests/test_roundtable_skills.py
      (不改动现有代码, RoundRobinGroupChat 仍可用)
PR-2  改造 base_autogen_roundtable.py: 加 _build_graph_flow + _is_moderator_final_json + 终止
      + 3 个 termination 字段 + _build_agents 改读 skills/
PR-3  Fallback 路径: run_with_fallback() + tests/test_roundtable_fallback.py
PR-4  双格式输出: moderator.finalize_template Markdown + JSON + tests + 前端适配
PR-5  CHANGELOG + AGENTS.md 同步 (删除"圆桌 prompt 硬编码" 表述)
```

## 7. 后果

### 7.1 收益

- **决策质量提升**: Plan-then-Execute + Moderator 追问, 矛盾被显式识别与回应
- **思考可审计**: 每 agent 按 thinking_template 5 步输出, 审计员能验证推理链
- **可独立维护**: 5 个 skill 文件, 改某个角色的思考模板不影响其他
- **可独立测试**: 每个 skill 单元测试, 不依赖 AutoGen 运行

### 7.2 代价

- **max_turns 10 → 20**: 单板块 LLM 调用从 5 → 10, 延迟 2 倍
- **批处理总延迟**: 8 板块 × 10 turns × 15s ≈ 1200s = 20min (按 LLM 平均 15s/次)
- **新依赖复杂度**: GraphFlow 是 autogen-agentchat 0.4+ API, 文档较少, 可能踩坑
- **Moderator 提问质量依赖 LLM**: 提问失败会触发 fallback, 决策降级到单轮

### 7.3 回滚方案

PR-1 ~ PR-4 任一阶段出问题可单独回滚, 最后完整回滚 = `git revert` PR-1 ~ PR-4 的 commit +
删除 `roundtable/skills/` 子包。`base_autogen_roundtable.py` 回滚到 RoundRobin 单轮。

## 8. 工期 (用户口径: 1 天, 实际估算 3 周)

用户口径 1 天 (即时反馈期望), 实际拆分:

```
PR-1: 1-2 天 (新建 + tests, 纯写代码)
PR-2: 3-5 天 (核心改造, GraphFlow API 调试 + 集成测试)
PR-3: 1-2 天 (fallback)
PR-4: 1-2 天 (双格式 + 前端)
PR-5: 0.5 天 (docs)

总计 ~2-3 周, PR-1 可在 1 天内交付作为里程碑。
```