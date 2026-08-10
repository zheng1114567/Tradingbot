# 钱盾 · 圆桌 · AI Agent 上下文快照

> **目的**：让 AI Agent（Claude / Codex / Cursor / Mavis / 子 agent）或新人在 **5 分钟内**
> 知道项目长啥样、在干啥、有啥坑、哪些不能动。不用从零扫代码。
>
> **维护人**：Mavis / 人类作者
> **更新规则**：每完成一个 Layer / 改一个核心架构时更新"§ 6 当前状态"；每加新规约时更新"§ 7 不变量"
> **被谁读**：所有发任务给子 agent 时必读；新协作者第一份必读

---

## 1. 项目一句话

A 股板块 ETF 智能分析系统。LangGraph 1.x + LangChain 1.x + FastAPI，多智能体（11 Agent + 圆桌 5 角色）盘后生成观察池，三层硬风控不可覆盖，单租户、不接实盘、研究辅助性质。

**唯一对外入口**：`python -m advanced_trading_agent.web.console`（Web console）。CLI / REPL 已于 2026-07-31 全删。

---

## 2. 架构速记

```
入口层     web/console.py (FastAPI, 唯一对外入口)
             │
扫描层     data_agent/scanner.py (4 通道) + data_agent/local_cache.py (JSON/Parquet)
             │
数据层     data_agent/data_agent.py (6 阶段: input→raw→cleaned→analysis→payload→final)
             │
决策层     roundtable/ (LangGraph supervisor: 主 Agent 派发 4 worker 并行 + Moderator 终裁)
             │
风控层     risk/hard_risk.py (代码层) + risk/soft_risk.py (LLM 软风控)
             │
记忆层     agents/memory_agent.py (JSONL 对话/决策存储)
```

**关键不变量**：数据采集/清洗/因子必须确定性执行；LLM 只在 tier1/tier2 已就绪后才介入。

---

## 3. 必读（按时间预算）

| 时间 | 必读 |
|------|------|
| 5 分钟 | **本文件** |
| 30 分钟 | 本文件 + `AGENTS.md` + `docs/research/launch-readiness-2026-07-31.md`（主报告）|
| 2 小时 | 上面 + `量化交易方案设计.md`（设计文档 52k）|
| 深度 | 上面 + 关键文件（见 § 4）|

---

## 4. 关键文件位置（按"想改什么"分组）

| 想改什么 | 必读 |
|---------|------|
| Agent prompt / spec | `src/advanced_trading_agent/agents/specs.py`（v2 6 段结构） + `agents/contract.py`（ReAct 构造） + `agents/schemas.py`（Pydantic 输出）|
| 数据准备 | `src/advanced_trading_agent/agents/data_prep_agent.py`（ReAct 指挥者）+ `tool_nodes/data_prep_tools.py`（4 个白名单确定性工具，无 vendor 层）|
| 圆桌 | `src/advanced_trading_agent/roundtable/base_autogen_roundtable.py`（基类 + `_build_graph_flow` 双轮拓扑） + `etf_watchlist_autogen.py` / `market_hotspot_autogen.py` + `skills/`（5 个角色 skill） |
| 风控 | `src/advanced_trading_agent/risk/hard_risk.py`（**单一事实源，不可改不改**）+ `soft_risk.py` |
| 数据采集 | `src/advanced_trading_agent/data_agent/scanner.py`（扫描）+ `collector.py`（供应商适配）+ `vendor_router.py`（回退链）+ `local_cache.py`（缓存）+ `envelope.py`（DataEnvelope，PIT/Provenance 单一事实源，ADR-0030）|
| LLM | `src/advanced_trading_agent/llm/client.py`（重试+熔断+多 provider）+ `provider_registry.py` |
| Web 后端 | `src/advanced_trading_agent/web/console.py`（主入口）+ `metrics.py`（prometheus）+ `security.py`（鉴权+限流）|
| Web 前端 | `src/advanced_trading_agent/web/templates/base.html` + `static/app.css` + `static/console.js`（单页 SPA，Layer 2-F 会拆 5 tab）|
| 回测 | `src/advanced_trading_agent/backtest/engine.py` + `metrics.py` |

**修改某个模块前，先 grep 一下"谁 import 它"** — 改 spec.py / hard_risk.py / web/console.py 这种核心文件会触发大面积更新。

---

## 5. 关键命令

> **先激活 venv**：`$env:Path = ".\.venv\Scripts;$env:Path"`（Windows） /
> `source .venv/bin/activate`（macOS / Linux）。完整命令表见 [AGENTS.md §4 / §8](../AGENTS.md)。
>
> 下面的命令都假设 venv 已激活。

| 场景 | Windows (PowerShell) | macOS · Linux (bash) |
|------|----------------------|----------------------|
| 启动 web console | `python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766` | `python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766` |
| 跑默认单测 | `pytest -m "not live and not network" --tb=short -q` | `pytest -m "not live and not network" --tb=short -q` |
| 跑单个用例 | `pytest tests/test_<file>.py -v` | `pytest tests/test_<file>.py -v` |
| 静态检查 | `ruff check .` | `ruff check .` |
| 格式校验 | `ruff format --check .` | `ruff format --check .` |
| /healthz | `irm http://127.0.0.1:8766/healthz` | `curl -sf http://127.0.0.1:8766/healthz` |
| /readyz | `irm http://127.0.0.1:8766/readyz` | `curl -sf http://127.0.0.1:8766/readyz` |
| /metrics | `irm http://127.0.0.1:8766/api/v1/system/metrics` | `curl -sf http://127.0.0.1:8766/api/v1/system/metrics` |
| e2e 烟测 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\smoke.ps1` | `bash scripts/smoke.sh` |

---

## 6. 当前状态（最近 3 次重要改动）

### 2026-08-10 · 数据源收敛 + DataAgent 自主补数 (东财 DPI 屏蔽全替代)
- **数据源全替代**: mootdx 通达信 TCP (A 股全市场日线 43ms/只 + 沪深300 指数),
  腾讯 PE/PB 估值 (107 行业分位+样本) + ETF 日线 (fqkline) + 委比, 天天基金 ETF 前十大
  持仓 (fundf10 域可用, 港股 5 位代码), baostock 估值恢复 (login 超时保护)
- **DataAgent 缺失时确定性自主补**: `_try_fast_ready` 三态 (就绪→快速 / 缺失→
  trigger_data_collection 自动补齐→复查 / 仍缺→LLM 判断), 不再依赖 LLM 决定"补不补"
- **缓存保护 (防"能拿却拿不到")**: `route_to_vendor` 参数过滤 (allow_online_repair),
  DailyStore 迁移防重, board_index 空不覆盖, 估值样本 0 覆盖, capital_flow schema 修复,
  mootdx thread-local 连接池防 socket 泄漏
- **圆桌质量**: skill 强制推荐段 (仿 TradingAgents) + R2 精简提速 + R1 强制表格 +
  证据门禁误伤修复 + 基于已有数据规则 + 委比注入
- **前端**: agent 完整发言 (含表格) 进对话流
- 验证: 8.10 e2e 缺失 18→1, 估值样本 0→27, 耗时 489→268s

### 2026-08-08 · LangGraph 圆桌迁移 (ADR-0023/0025) + 流式/思考/心跳
- **AutoGen 全量移除**：`roundtable/base_autogen_roundtable.py` + `market_hotspot_autogen.py`
  物理删除；`pyproject.toml` autogen extra / `requirements.lock` / venv 包全部清掉；
  `config.py` 配置键改 `roundtable_*`；源码 0 处 `import autogen`
- **新引擎 `roundtable/roundtable_engine.py`（LangGraph supervisor）**：主 Agent（System
  Agent）LLM 路由派发 → round1 4 worker **并行**（market/event/analysis/risk）→
  Moderator 逐人提问 → round2 并行回应 → Moderator 终裁 JSON；MemorySaver checkpointer
  （conversation_id → thread_id，支持多轮追问）；worker 失败/终裁 JSON 缺失抛
  `RoundtableRunError`（ADR-0019 不变）
- **`LLMClient.chat_stream()`**（ADR-0024）：text/thought 双通道，`<think>`/`reasoning_content`
  状态机拆分；`_parse_structured` 不再丢弃推理
- **SSE 增强**：新增 `agent_token`（打字机）/ `agent_thought`（深度思考折叠区）/
  `supervisor_decision`（主 Agent 派发）事件；25s `:ping` 心跳；`id:` 序号 + 事件缓冲
  + `Last-Event-ID` 断线幂等续传（不重跑 LLM）
- **前端**：timeline.js/main.js 打字机渲染 + 🧠 深度思考折叠区（agent_evidence 到达时清理临时卡片）
- 测试：`test_roundtable_langgraph.py` 新增（NEUTRAL 强制/并行 fan-out/SSE 词汇）；
  6 个旧测试文件适配新引擎

### 2026-08-08 · 接口缺陷修复 (两轮 15 项)
- **硬风控接入 market_hotspot 主路径**：`_collect_market_hotspot_data` 用 cache-only scanner 采 ST/停牌/退市列表, 圆桌推荐 emit 前对每个 ETF 执行 `hard_risk.check_all`, HARD_VETO 剔除并进 warnings (AGENTS.md §3.1)
- **圆桌失败兜底删除** (ADR-0019 对齐)：异常/FAILED 不再产假推荐, 只发 SSE error
- **`check_data_health` 缺参修复** (白名单工具复活)；**`POST /api/v1/system/report-error` 补齐** (前端 404)
- **Moderator 终裁 final_decision/pressure 透传** verdict 卡；`_scan_market_hotspots` 假参数/假字段修复
- **死代码清理 (Task 3 部分)**：删 `simulator/`、`backtest/sector_backtest.py`、`data_agent/baostock_guard.py` + 连带测试

### 2026-08-06 · UI 重构 · chat-first 单视图 (spec 2026-08-06)
- **单视图架构**：删 5 tab 导航 → 1 chat 视图 + 右抽屉 2 tab（LLM Key + 数据采集）
- **console.js 拆 6 模块**（5671 → 6）：chat / timeline / popover / drawer / sse / utils
- **重写 base.html**（750 → 123 lines）：顶栏玻璃磨砂 + 聊天区 + 输入区 + 抽屉 + popover
- **加 app.css**（+378 lines）：5 角色色 timeline / VERDICT climax 卡 / 3-callout 最终回复 / Provider chips
- **SSE 驱动**：send message → conversation_started → agent_evidence × N → verdict → final_reply
- **新增 endpoint**：`GET /api/v1/system/llm-config`（drawer LLM Key tab 数据源）
- **契约审计**：`scripts/audit_frontend_backend_contract.py` 扫描 JS fetch ↔ FastAPI 路由
- **契约测试**：`tests/test_frontend_backend_contract.py` 7 active + 2 xpass(legacy) tests
- **保留 5-tab UI**：`base.legacy.html` + `console.legacy.js` 入 git 历史供回滚参考
- **17 处 emoji → SVG**（Lucide/Tabler 风格线条 + currentColor）已落地 mockup + 实际 web

### 2026-08-06 · 数据准备 ReAct Agent + 手动确认 Gate (ADR-0019)
- **DataPrep React agent（方案 A）**：LLM 只调 4 个白名单确定性工具（check_cache_readiness /
  check_data_health / trigger_data_collection / get_coverage_report），输出 DataPrepReport
  （ready/degraded/insufficient）准备就绪报告；绝不直接调 vendor 层
- **确认 gate**：market_hotspot 分支拆两段——准备段（数据事件 → LLM 报告 →
  `confirmation_requested` 停住）→ 用户点确认（`POST /api/v1/roundtable/confirm` 幂等）→
  `session_token` 续流跑 GraphFlow 圆桌
- **System Agent 路由**：意图→数据域依赖表（`_data_scope_domains`）驱动数据准备检查范围
- **ADR-0019**：LLM/圆桌失败一律直接报错（不再返回 fallback result）
- **specs.py 10 → 11**：新增 data_prep v1.0.0（6 段全填）

### 2026-07-31 · lint + 烟测收尾
- **ruff 0 errors**：原 45 个错（`ruff check . --fix` 自动修 38，手补 6 个 F841）→ 当前 `ruff check .` 干净
- **smoke 端口预清**：`scripts/smoke.ps1` / `smoke.sh` 启动前自动 kill 占用端口的旧进程；解决 `[Errno 10048]` 复现问题
- **§5 改写为双平台命令表**：与 `AGENTS.md` v1.1 对齐（PowerShell / bash 双列）

### 2026-07-31 · 上线前整改 (Layer 0 + 1 + 2)
- **11 Agent spec 全部升级 v2 6 段**：`specs.py` 加 9 字段，11 agent 全部 v2.0.0（含 4 个新增 system / memory / report / approval；2026-08-08 口径修正：实际注册 11 key，非 12）
- **删 CLI**：`src/advanced_trading_agent/cli/` (11 文件) + `interactive_cli.py` 物理删除；`main.py` 改成薄壳 re-export；业务函数迁到 `core/cli_helpers.py`
- **Web 可观测**：`/healthz` `/readyz` `/api/v1/system/metrics` + `X-Request-Id` 中间件 + `web/metrics.py` 模块
- **LLM 加固**：`retry_with_backoff`（指数退避 + jitter）+ `CircuitBreaker`（closed/open/half_open）
- **部署**：`Dockerfile`（多阶段 + 非 root）+ `docker-compose.yml`（必设 token）+ `.env.example`（6 分组）
- **Harness**：`harness/{contracts,workflows}/` 脚手架 + `.pre-commit-config.yaml` + PR/Issue 模板 + 4 份 ADR
- **API v1**：`/api/*` 全部迁移到 `/api/v1/*`（roundtable / portfolio / risk / data / memory / system）；旧路径 301 redirect；统一 `{ok, data, meta}` 响应；12 种错误码；POST 幂等键
- **e2e 烟测**：`scripts/smoke.sh` + `scripts/smoke.ps1` + `.github/workflows/smoke.yml`
- **UI 拆 5 tab**：圆桌 / 账户 / 风控 / 数据 / 复盘（Layer 2-F+C 完成时）

### 2026-07-12 · Phase 0.5
- A 股特化 Agent：hot_money / policy / unlock / risk
- scan + collect 合并

### 2026-07-11 · Phase 0
- DataAgent 6 阶段流水线
- 多供应商回退链（akshare → eastmoney → efinance → local_cache）
- LocalCache JSON + Parquet

---

## 7. 不变量 / 已知坑（**改前必读**）

### 7.1 硬风控
- `risk/hard_risk.py` 是**单一事实源**，LLM 不可覆写
- 改硬风控逻辑**必须**写 ADR（参见 `docs/ADR/`）
- **2026-08-08**：market_hotspot 主路径（web 直连 roundtable）已接入 `hard_risk.check_all` ——
  `_collect_market_hotspot_data` 经 cache-only scanner 采 ST/停牌/退市列表, 推荐 emit 前逐 ETF
  过滤 HARD_VETO。（2026-08-08 死代码清理后 `graph/` 目录仅剩 `__init__.py`，
  原 risk_nodes/system_agent 等 LangGraph 节点已删除；生产调用点仅 `web/console.py` 一处，
  其余为测试。）

### 7.2 LLM
- LLM api_key 永不入 git；`ATA_LLM_CIRCUIT_*` 走 env
- LLM 工具调用走 `tool_nodes/registry.py` 白名单；调用未注册工具 = 拒答
- 熔断器开启时不发请求，抛 `CircuitOpenError`

### 7.3 Agent spec
- 每个 Agent **必须**在 `agents/specs.py` 注册 `AgentSkillSpec`
- v2 6 段：role_contract / input_contract / output_contract / boundary_rules / failure_modes / reject_phrases + few_shot_examples
- `version` 字段：破坏性变更 +1.0，向后兼容 +0.1

### 7.4 圆桌
- 每个 Agent 第一行必须写 `role=XXX`（与 display_name 一致）
- 引用证据必须用 `[ev_xxxxx]` ID；裸字符串引用 → 拒答
- Risk Manager 只能输出 `neutral / downgrade / veto`
- **ADR-0018/0023/0025（2026-08-08）**：圆桌 = **LangGraph supervisor**（`roundtable/roundtable_engine.py`），
  AutoGen 已全量删除。拓扑：主 Agent（System Agent）LLM 路由派发 → round1 4 worker 并行
  → Moderator 逐人提问 → round2 回应 → Moderator 终裁 JSON（`final_decision + pressure`）；
  `LLMClient.chat_stream()` 流式；MemorySaver checkpointer 支持多轮追问；失败 → 抛
  `RoundtableRunError`（ADR-0019：直接报错，不静默降级）
- **ADR-0011**：任一 Round 1 evidence Agent 报 `stance=neutral` 且 `data_status=insufficient`
  → 终裁强制 WATCH + pressure=neutral（collect_round1 节点确定性判定 + 终裁记录同步改写）
- **2026-08-07（chat-first 审计）**：市场热点数据准备段**不再停在 `confirmation_requested`** — 前端无确认按钮，数据就绪自动续流圆桌；`insufficient` 直接报 error。`session_token` 机制保留（API 调用方仍可两段式），但 Web 主链路自动续流
- **2026-08-07（chat-first 审计）**：聊天主链路 = 两步契约 —— `POST /api/v1/roundtable/run` 返回 JSON accepted（conversation_id），`GET /api/v1/roundtable/stream` 以 SSE 流式执行并翻译成前端事件词汇（conversation_started / agent_token / agent_thought / supervisor_decision / agent_evidence / verdict / final_reply / error，见 `_adapt_frontend_events`）
- 5 个 skill 文件在 `roundtable/skills/`（market/event/analysis/risk/moderator，moderator 用 integrate/question/finalize 三模板）
- SSE 事件带 `id:` 序号 + `_SSE_EVENT_BUFFER`（200 条/会话）+ `Last-Event-ID` 幂等续传；25s `:ping` 心跳

### 7.4.1 Agent 范式（ADR-0027，Chat+CoT）

**不用 thinking 模型**：统一 chat 模型（qwen-plus / deepseek-chat / MiniMax-M3），
深度思考靠 skill 的 `thinking_template` 显式 CoT（分步推理写进报告正文，
不产生 `agent_thought` 事件）。`deep_think_llm` 默认 = `llm_model`。

| Agent | 范式 | 形态 |
|-------|------|------|
| 4 个分析 worker | CoT + Reactor（think-act-think） | 按 thinking_template 分步 CoT → 数据不足时输出工具请求 JSON `{"tool", "args"}` → 框架白名单确定性执行（`_try_tool_round`）→ 结果回注 → 继续分析 |
| DataPrep | ReAct | langchain create_agent 真 tool-calling 循环（检查→决定→采集→复查） |
| Moderator 终裁 | CoT → 结构化 JSON | 整合双轮 → 终裁 JSON（`final_decision+pressure`） |
| 主 Agent（Supervisor） | 一次性路由决策（非 ReAct 循环） | 结构化输出 `RouteDecision`（派哪些 worker + 模式）→ 图结构保证流程 |

**工具白名单**（`tool_nodes/registry.py`，`ATA_ROUNDTABLE_TOOLS` 默认开）：
market=`get_sector_rotation/get_capital_flow/get_sector_rank/search_news/web_search`；
event=`search_news/web_search`；analysis=`get_daily_bars/web_search`；
risk=`get_etf_spot_detail/web_search`；moderator=无；data_prep=`check_*/trigger_data_collection/get_coverage_report`。
分析数据由扫描层确定性注入（角色数据视图隔离），工具仅做“数据不足时核实”。

### 7.5 状态
- LangGraph state 字段白名单：`agent_evidence` / `agent_tool_calls` / `agent_self_checks`
- 扩 state 字段会破坏 LangGraph 兼容性

### 7.6 数据
- 北向资金数据**依赖** push2.eastmoney.com，无替代源（ADR-0031 禁止 proxy 伪装；
  缺源时 `is_proxy=True / proxy_reason="dragon_tiger_proxy_for_northbound"`，
  文件名 `*_proxy_*`，不进 worker view）
- ST/停牌名单**部分**（仅 5 只启发式黑名单）；2026-08-10 工作树缓存已扩到
  ST 205 / 停牌 4，但来源元数据待 ADR-0030 接入
- 日线走 mootdx TCP（绕过 HTTP DPI）
- 新闻缓存薄（样本 ~50 条）
- **DataEnvelope（PIT/Provenance 强制，ADR-0030）**：所有数据记录必须带
  `as_of_date/event_time/available_at/ingested_at/source/source_endpoint/
  upstream_family/schema_version/raw_hash/quality_flags/is_proxy`；
  `available_at > run_time` → 字段标记 unavailable → 关键字段缺失走
  `data_status=insufficient` → 触发 `force_neutral` 路径
- **proxy 旁证约束（ADR-0031）**：worker prompt 头部硬约束"is_proxy=true 仅旁证、
  不得作为推荐主因"；`market_hotspot._worker_specs.block_proxy_methods` 默认含
  `get_northbound_top10`

### 7.7 Memory Outcome 闭环（ADR-0035 占位）
- `decision.pending` 在 1/3/5/10 交易日后由 `agents/outcome_resolver.py` deterministic 结算
- 失败不阻塞 outcome 写入（记 `errors[]`）
- LLM reflection 留作 ADR-0035 后续 task，本 Sprint 只 deterministic
- `pending` 永不因 rotation 删除；resolved 才按容量/年龄淘汰

### 7.8 部署 (v7)
- v7 起项目无内置 token 鉴权; 生产环境必须用反向代理 (nginx / Caddy / cloud LB) 做 TLS + 鉴权
- Dockerfile 走 `requirements.lock`（不用 `requirements.txt`，锁版本）
- docker-compose 不再要求 `ATA_WEB_AUTH_TOKEN` env

---

## 8. 给子 agent 派任务的标准结构

发任务给子 agent 时，按以下顺序组织 prompt：

```
## 任务
[一句话说明要做什么]

## 工作目录
[绝对路径]

## 必读（按优先级）
1. harness/AGENT_CONTEXT.md（5 分钟）
2. [本任务相关的具体文件]

## 要做的事
[步骤化清单，每步验收标准]

## 不要做
[明确禁区，避免越权]

## 验收标准
- [ ] 测试通过
- [ ] ruff 干净
- [ ] 不破已有测试

## 完成后
[≤N 行的回报模板]
```

**关键原则**：
- 永远先让子 agent 读 `harness/AGENT_CONTEXT.md`，不重复列项目背景
- "必读"只列**本任务**新增/重点看的文件
- "不要做"必须明确（避免子 agent 越权改其他模块）
- 验证项具体到命令（`pytest tests/test_xxx.py -v`），不只是"测试通过"

---

## 9. 已知待办（按优先级）

| 优先级 | 任务 | 状态 |
|--------|------|------|
| P0 | Layer 1-E API v1 改造 | Layer 1 跑中 |
| P0 | Layer 1-G e2e 烟测 + ADR | Layer 1 跑中 |
| P0 | Layer 2-F+C UI 拆 5 tab + scan 实时进度 | E 完成后启动 |
| P2 | 清理项目遗留 ruff 错（autogen F821 / E701 一行多 if）| ✅ 2026-07-31 完成（0 errors） |
| P2 | docs/API.md 文档化所有端点 | E 完成后 |
| P2 | **死代码清理 (2026-08-08 完成)**：幽灵 spec + workflow 死图 + cli_helpers 链 + backtest 非 engine + 死工具 + sector_etf_workflow/sector_qa + account/execution 包 + core cache_manager/data_quality + planner 全部删除 | ✅ 全部删完 |
| P2 | 北向资金接付费源 | 不在本轮 |

---

**最后更新**：2026-08-08（§6/§7.4 加 LangGraph 圆桌迁移 ADR-0023/0025 + 流式/思考/心跳/续传）· 维护人：Mavis + author
