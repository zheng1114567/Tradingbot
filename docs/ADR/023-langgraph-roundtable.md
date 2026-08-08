# ADR-0023 · 圆桌从 AutoGen 迁移到 LangGraph 确定性 DAG

- 状态：Accepted（2026-08-08）
- 覆盖：ADR-0018（GraphFlow 双轮 Plan-then-Execute）、ADR-0022（隔离上下文编排）
- 关联：ADR-0011（NEUTRAL 强制路径）、ADR-0019（失败直接报错）

## 背景

ADR-0018 采用 AutoGen 0.7.5 `GraphFlow`（DiGraphBuilder）实现"圆桌讨论"；
ADR-0022（2026-08-08）实测共享上下文导致角色漂移，已把主路径替换为手写
`_isolated_team_stream`（隔离上下文、双轮 for 循环确定性编排）。此时 AutoGen
仅剩两个用途：`AssistantAgent`（角色 prompt 壳 + 流式 chunk 事件）和
`OpenAIChatCompletionClient`（model client）。`_build_graph_flow` 成为
`ATA_ROUNDTABLE_TOOLS=0` 时的备用路径，与 `_isolated_team_stream` 双实现并存，
维护成本高。

现状拓扑（`_isolated_team_stream`）本质是**固定三段流水线**：

```
Round1: 4 角色独立报告（串行 for）→ Moderator 逐人提问 → Round2: 4 角色回应（串行 for）→ Moderator 终裁 JSON
```

无自由发言权交接、无消息路由、无终止条件问题 —— 用"开放多 agent 对话框架"
（AutoGen GroupChat/GraphFlow）承载固定流水线属机制错配。

## 决策

1. **改用 LangGraph StateGraph（langgraph>=1.1.0，项目已声明依赖）实现两轮讨论 DAG**，
   彻底移除 autogen（`autogen-agentchat` / `autogen-ext[openai]`）。
2. **保留讨论语义**：Round1 四角色独立报告 → Moderator 逐人提问 → Round2 各角色
   回应 → Moderator 终裁 JSON。这不是删除讨论，是把"圆桌机制"换成"确定性 DAG"。
3. **Round1 / Round2 并行**：两轮内 4 角色各自独立（ADR-0022 已证实隔离上下文更稳），
   LangGraph `Send` fan-out 并行执行 → 首轮延迟从 4 次串行 LLM 降到 ≈1 次。
4. **token 级流式 + 思考透传**：节点内用 `LLMClient.chat_stream()`（见 ADR-0024）
   yield token 增量；`reasoning_content` / `<think>` 块拆分出 `thought` 通道，
   前端渲染可折叠"深度思考"区。此前 autogen 已发 `ModelClientStreamingChunkEvent`
   但 run_stream 只取"开始发言"信号、丢弃 chunk 内容；`<think>` 在
   `_parse_structured` 中被剥离丢弃。
5. **事件词汇保持兼容**：`run_stream` 继续 yield `(kind, payload)` 元组
   （speaking / token / thought / speak / tool_call / done_speaking / status / result），
   console.py `_drive` 只加 `token` / `thought` 两个分支。
6. **终裁结构化**：Moderator 终裁用 `LLMClient.chat(response_format=ModeratorFinalVerdict)`
   （json_schema strict），不再从对话文本 regex 抠 JSON。

## 保留的硬约束（不因迁移放宽）

- ADR-0011：任一 Round1 evidence agent 报 `stance=neutral` 且 `data_status=insufficient`
  → 最终裁定强制 NEUTRAL（在 Round1 汇总节点确定性判定）。
- Risk Manager 只输出 neutral / downgrade / veto。
- 终裁 JSON 必须含 `final_decision`（RECOMMEND/WATCH/REJECT）+ `pressure`
  （upgrade/neutral/downgrade）。
- `role=XXX` 第一行、`[ev_xxxxx]` 证据引用、P0-1 disclaimer、`hard_risk.py` 单一事实源。
- ADR-0019：失败直接抛错（`RoundtableRunError`），不静默降级，不发假推荐。
- 工具白名单 `tool_nodes/registry.py` 语义不变（工具模式默认关闭，`ATA_ROUNDTABLE_TOOLS=1` 开启）。

## 影响面

| 文件 | 动作 |
|------|------|
| `roundtable/base_autogen_roundtable.py` | 删除（1587 行，引擎逻辑迁移） |
| `roundtable/market_hotspot_autogen.py` | 删除（context 构建纯函数迁入新文件） |
| `roundtable/market_hotspot.py` | 新建：LangGraph 引擎 + context 纯函数 |
| `roundtable/skills/` | 保留（5 角色 skill 是 prompt 数据，不依赖 autogen） |
| `roundtable/schemas.py` | 保留 + 新增 `ModeratorFinalVerdict` |
| `llm/client.py` | 新增 `chat_stream()`（ADR-0024） |
| `web/console.py` | import 改向；`_drive` 加 token/thought 分支；SSE 心跳 |
| `web/static/timeline.js` / `main.js` / `app.css` | 打字机渲染 + 思考折叠 |
| `config.py` / `data_agent/etf_watchlist.py` / `tool_nodes/registry.py` | 移除 autogen 引用 |
| `pyproject.toml` | 移除 autogen extra |
| 测试 | 重写 roundtable 测试；新增 stream/心跳/契约测试 |

## 风险与回滚

- 风险：引擎重写引入行为漂移（NEUTRAL 触发、终裁 JSON 契约、事件时序）。
  缓解：契约测试锁事件词汇；skills 不改；终裁 schema 与旧 JSON 字段逐字对齐。
- 回滚：git revert 本 ADR 提交（autogen 代码仍在 git 历史，`base.legacy` 模式同策略）。
