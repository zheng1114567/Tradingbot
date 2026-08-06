# 数据准备 ReAct Agent + 手动确认 Gate + System Agent 编排 — 设计文档

- 日期：2026-08-06
- 状态：已确认（brainstorming 第 1/2/3 节）
- 关联：ADR-0018（GraphFlow 双轮）、AGENTS.md §3.2（采集确定性）

## 1. 背景与问题

当前"数据源总是有问题"的根因已修复（cache_manifest 并发写锁，见 CHANGELOG 2026-08-06），
但数据准备阶段存在三个体验/架构问题：

1. **数据准备是静默流水线**：用户输入问题后，`data_start → data_source → data_quality`
   只有系统状态消息，没有"回答"性质的确认，用户不知道数据是否真的可以支撑分析。
2. **无人在环确认**：数据就绪后直接进圆桌，用户无法在"数据不足/想补数据"时介入。
3. **失败静默降级**：LLM/圆桌失败走 fallback result，用户看不到明确错误。

本设计把数据准备升级为**真实 ReAct agent**，引入**手动确认 gate**（human-in-the-loop），
并由 **System Agent（组长）承担问题分析与派发**。

## 2. 目标

1. DataAgent 变成真实 ReAct agent：LLM 指挥**白名单内的确定性采集工具**，采集完成输出
   "准备就绪"自然语言报告。
2. 前端展示**可折叠实时进度条** + 自然语言报告消息。
3. 数据就绪后发出**手动确认消息**，用户点击确认后才进入圆桌（自动续流）。
4. 数据不足时用户可用自然语言（"重新采集"）让 agent 重新采集。
5. 后续提问时 System Agent 分析问题并派发：需要补数据 → DataAgent 增量检查/采集；
   已够 → 直接进圆桌。
6. **LLM/圆桌失败一律直接报错**（修订 ADR-0018 的 fallback 约定），不静默降级。

## 3. 关键决策（已与用户确认）

| 决策点 | 选择 |
|--------|------|
| 输出形态 | C：结构化状态卡 + 自然语言确认消息 |
| ReAct 程度 | A：LLM 指挥确定性采集工具（不碰 vendor 层） |
| 确认后流程 | A：自动续流（session token 验证 data_ready） |
| 主 agent | 现有 System Agent（组长）扩展派发职责 |
| LLM/圆桌失败 | 一律直接报错（数据准备 + 圆桌都改） |

## 4. 架构

```
用户提问
  → [System Agent 组长] 分析意图 + 数据需求
       └─ 确定性路由（现有 intent 分类器）+ 「意图→数据域」依赖表；open 类 LLM 兜底
  → [DataAgent ReAct agent]
       ├─ 检查覆盖（check_cache_readiness / check_data_health）
       ├─ 缺口 → trigger_data_collection（确定性采集，实时进度）
       ├─ LLM 汇总 → data_report「准备就绪」报告
       └─ 数据不足 → 报告说明，等用户指令
  → [确认 gate] confirmation_requested → 用户点确认 → POST confirm（校验 data_ready）
  → [自动续流] → GraphFlow 双轮圆桌 → Moderator 终裁 → 报告
```

### 组件清单

| # | 组件 | 位置 | 说明 |
|---|------|------|------|
| 1 | DataAgent ReAct agent | `agents/data_agent_agent.py`（新）+ `agents/specs.py` 注册 6 段 spec v1.0.0 | 用现有 `contract.build_react_agent` 构造。**类名避开现有 `data_agent/data_agent.py` 的 `DataAgent`**，命名如 `DataPrepReactAgent`，避免 import 冲突 |
| 2 | DataAgent 工具白名单 | `tool_nodes/registry.py` | `check_cache_readiness` / `check_data_health` / `trigger_data_collection` / `get_coverage_report`；**无 vendor 工具** |
| 3 | System Agent 组长扩展 | `system_agent.py` + 数据依赖表 | 加"分析问题+派发"职责 |
| 4 | 意图→数据域依赖表 | `web/` 或 `data_agent/` 新常量 | "北向资金"→northbound；market_hotspot→全量 |
| 5 | 会话状态（确认 gate） | `web/console.py` 内存 dict | `session_id → {trade_date, data_ready, coverage_snapshot}`；幂等 + 锁 |
| 6 | SSE 协议扩展 | `web/console.py` | 新增 `data_report` / `confirmation_requested` / `confirmation_accepted` |
| 7 | 前端 | `console.js` + `app.css` | 可折叠进度条、报告气泡、确认按钮、续流逻辑、错误卡片 |

## 5. 数据流与 SSE 时序

### 初始提问

```
POST /api/v1/roundtable/run {q, trade_date}
→ SSE 流：
   session_meta
   data_start
   build_cache_progress*          （可折叠进度条）
   data_source / data_quality     （已有）
   data_report                    （DataAgent LLM 报告）
   confirmation_requested {session_token}
→ 用户点确认
POST /api/v1/roundtable/confirm {session_token}   （幂等）
→ 自动续流（新 SSE）：
   confirmation_accepted
   agent_speaking*                （GraphFlow 双轮）
   verdict                        （Moderator 终裁）
   report / memory
```

### 后续提问 / 重新采集

```
用户发新消息（"分析XX" / "重新采集" / "补北向数据"）
→ System Agent 路由：
   需要补数据 → DataAgent 增量检查/采集 → data_report → 再确认
   数据已够   → 直接进圆桌（无确认 gate）
   "重新采集" → DataAgent 定向/全量重采 → 报告 → 确认
```

## 6. 错误处理（统一为"直接报错"）

- **数据准备阶段 LLM 失败** → SSE `error` + 前端红色错误卡片，流程终止，用户可重试。
- **圆桌阶段失败**（GraphFlow 构建失败/超时/未收敛/终裁解析失败）→ SSE `error`，
  不再返回带 `error_code` 的 fallback result（修订 ADR-0018 §失败路径，见 §9）。
- **确定性采集工具失败** → 仍是"数据不足"语义（报告缺口 + 等用户指令），不是系统错误。

## 7. 不变量保护

- 采集确定性（AGENTS.md §3.2）：vendor 链/6 阶段流水线原样，LLM 只通过白名单工具调用。
- 不补造数据：缺口只能写"数据不足"，NO_DATA 哨兵语义沿用。
- 硬风控不动；state schema 白名单不动（`agent_evidence` / `agent_tool_calls` / `agent_self_checks`）。

## 8. 测试策略

| 层 | 用例 |
|----|------|
| 后端 | DataAgent 工具白名单（拒 vendor）、报告 JSON 结构、缺口/就绪分支；确认 gate 状态机/幂等/并发锁/token 过期；SSE 时序（confirm 前无圆桌事件） |
| 圆桌 | GraphFlow 失败 → SSE error（改写 `test_roundtable_fallback.py` 6 例：fallback → 报错） |
| 前端 | 折叠进度条渲染、确认按钮→续流、错误卡片（沿用现有测试模式） |

## 9. 规约/文档影响

1. **新 ADR-0019**：圆桌失败路径由"带 error_code 的 fallback result"改为"直接报错"
   （修订 ADR-0018 §失败路径 + AGENTS.md §3.4/§7.4 相关描述）。
2. **CHANGELOG**：数据准备 ReAct agent + 确认 gate + 报错策略（用户可见变化）。
3. **specs.py**：新增 `data_agent` AgentSkillSpec（6 段 v1.0.0）。

## 10. 范围外（YAGNI）

- 不做会话状态持久化（内存态，重启丢失可接受；确认超时后用户可重新提问）。
- 不做"主 agent 全 LLM 编排"（保持确定性路由 + LLM 兜底）。
- 不重写采集引擎（DataCoordinator/scanner/vendor 链不动）。
