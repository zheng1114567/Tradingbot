# ADR-0022：圆桌角色工具化 + 通用 web 搜索（白名单）

- 状态：已实施
- 日期：2026-08-08
- 决策者：author + Mavis
- 关联：ADR-0018（GraphFlow 双轮）、AGENTS.md §3.5（工具白名单）

## 背景

圆桌 5 角色（Market/Event/Analysis/Risk/Auditor）此前是**单模型多角色编排**：
共享同一 LLM client 与系统上下文，无工具，只能消费 web 层注入的静态数据。
局限：

1. **角色上下文共享**：所有角色看到同一份 system_context（板块+涨幅榜+ETF 池），
   Risk 被热点情绪带偏不独立否决，各角色输出高度重复。
2. **无按需查询能力**：角色只能基于注入摘要发言；数据缺失时只能"数据不足"，
   无法主动搜索核实（易诱发 LLM 编造）。
3. **信息时效**：注入是请求时快照，角色无法补查最新数据。

## 决策

1. **角色数据视图隔离**（2026-08-08 先落地）：`market_hotspot_autogen._build_agents`
   按职责拆分 system_context —— Market 只见板块/涨幅榜、Event 只见新闻、
   Analysis 见板块+ETF 池+K线、**Risk 只见 ETF 风控数据**、Auditor 全量。
2. **白名单工具**（本轮）：新增 `tool_nodes/roundtable_tools.py` 5 个确定性工具，
   全部注册 `tool_nodes/registry.py`（AGENTS.md §3.5 白名单机制，LLM 调未注册
   工具 = 拒答）：

   | 工具 | 数据源 | 免费/无 key | 分配给 |
   |------|--------|------------|--------|
   | `search_news` | 东财 search-api-web 直拉 → 降级 get_news 链 | ✓ | Event、Market |
   | `web_search` | cn.bing.com HTML（中国网络可用，DDG 被墙）| ✓ | Event、Market、Analysis、Risk |
   | `get_sector_rank` | sector_ranking 缓存（只读）| ✓ | Market |
   | `get_etf_spot_detail` | etf_spot 缓存（只读）| ✓ | Risk |
   | `get_daily_bars` | SQLite/parquet 日线（只读）| ✓ | Analysis |

   - 工具失败返回 `{ok: False, error}` 不抛异常（不阻断圆桌）；LLM 收到失败
     应说"数据不足"而非编造。
   - `web_search` 不限 A 股数据域（通用 web 搜索）；Bing 直连验证 HTTP 200 +
     真实结果，DDG 在中国被墙（HTTP 000）。
   - Auditor/Moderator 不绑工具（终裁轮不乱查）。
3. **max_turns 10 → 14**：工具调用消耗轮次。
4. **工具调用日志进对话（可折叠）**：
   - roundtable `run_stream` 捕获 `ToolCallExecutionEvent` → `("tool_call", ...)`，
     **只含工具名 + 成功/失败**（不含参数/返回值，防敏感数据入对话 + 保持简洁）。
   - console `_adapt_frontend_events` 转 `tool_activity` SSE 事件。
   - 前端 `timeline.renderToolActivity` 用 `<details>` 可折叠块展示。

## 为什么不用 curl/bash 直拉

- 运行时**不给 LLM shell 权限**（任意命令执行 = 安全红线，白名单机制即为此）。
- "直拉"在 Python 层实现：requests 直连免费接口（东财/Bing）+ vendor_throttle
  限流保护 + 超时 + 降级链。curl 直拉已实测可行（东财新闻搜索、cn.bing 均
  无 key 返回真实数据）。

## 影响面

- `tool_nodes/roundtable_tools.py`（新增 5 工具）、`tool_nodes/registry.py`（注册）
- `roundtable/market_hotspot_autogen.py`（视图隔离 + tools 绑定 + max_turns）
- `roundtable/base_autogen_roundtable.py`（ToolCallExecutionEvent 转发）
- `web/console.py`（tool_call → tool_activity）
- `web/static/timeline.js` + `main.js` + `app.css`（可折叠工具块）

## 风险与缓解

| 风险 | 缓解 |
|------|------|
| LLM 滥调工具（慢/成本）| prompt 限"每轮最多 1-2 次"；Auditor 无工具 |
| 搜索被反爬/网络失败 | 工具容错 ok=False；web_search 可降级 |
| 工具结果泄漏敏感信息 | 日志只转工具名+状态，不含参数/返回值 |
| Bing 页面结构变化 | bs4 选择器 `li.b_algo` 容错（取不到 → ok=False）|

## 测试

- `tests/test_roundtable*.py` / `tests/test_market_hotspot*.py`：149 个 roundtable/
  console/契约测试全过（含工具绑定断言）。
- 手动验证：`_build_agents` 后各角色 `_tools` 正确（Market 3 个、Risk 2 个、
  Auditor 0）；`web_search("创新药 政策 2026")` 返回 5 条真实结果。
- e2e：MiniMax 完整流程（数据准备 → 圆桌双轮 → 工具调用日志 → verdict → final_reply）。

## 结论

圆桌从"单模型角色扮演"跨向"带工具的独立智能体"：角色数据视图隔离 +
白名单工具（含通用 web 搜索）+ 可折叠工具日志。仍共享 LLM client 与
GraphFlow 团队上下文（工具结果全局可见 = 共享事实，符合协作语义）；
完全独立 memory/context 留作后续（需更大架构改动）。
