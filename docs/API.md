# 钱盾 · 圆桌 · API 文档

> **版本**：v1.0.1 · **最后更新**：2026-08-08
> **基础 URL**：`http://127.0.0.1:8766`
> **源码**：`src/advanced_trading_agent/web/`

---

## 目录

- [基础信息](#基础信息)
  - [启动方式](#启动方式)
  - [鉴权](#鉴权)
  - [限流](#限流)
  - [通用响应格式](#通用响应格式)
  - [错误码](#错误码)
- [端点](#端点)
  - [系统（System）](#系统system)
  - [圆桌（Roundtable）](#圆桌roundtable)
  - [数据（Data）](#数据data)
  - [记忆（Memory）](#记忆memory)
  - [扫描（Scan）](#扫描scan)
  - [前端页面（HTML）](#前端页面html)
- [SSE 协议](#sse-协议)
- [幂等键](#幂等键)
- [旧路径重定向](#旧路径重定向)

---

## 基础信息

### 启动方式

```bash
# 设置 LLM API Key
export DASHSCOPE_API_KEY="..."   # 或 DEEPSEEK_API_KEY / OPENAI_API_KEY

# 启动服务（默认 loopback）
python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766

# 验证
curl http://127.0.0.1:8766/healthz
curl http://127.0.0.1:8766/readyz
```

### 鉴权

项目本身**无内置 token 鉴权**。所有 `/api/*` 端点在 loopback 上直接可访问。

生产环境部署**必须**使用反向代理（nginx / Caddy / cloud LB）做 TLS 终止 + 鉴权：

- 代理层负责拦截 / 重定向未授权请求
- web console 本身无鉴权逻辑，直接接受代理放行的请求
- 默认绑定 `127.0.0.1`，对外必须经过代理

### 限流

| 端点类别 | 限制 |
|---------|------|
| 默认 | 60 次/分钟/IP |
| 贵端点（`/api/v1/roundtable/*`）| 6 次/分钟/IP |

触发限流时返回 HTTP 429 + `Retry-After` header，错误码 `E_RATE_LIMITED`。

实现：`web/security.py::RateLimiter`（基于 IP + 路径家族）。

### 通用响应格式

`/api/*` 端点的响应经全局中间件包装为统一 envelope：

**成功**：
```json
{
  "ok": true,
  "data": { ... },
  "meta": { "request_id": "req_abc123", "took_ms": 12.34 }
}
```

**失败**：
```json
{
  "ok": false,
  "error": {
    "code": "E_VALIDATION",
    "message": "missing required field: code",
    "details": { "detail": "..." }
  },
  "meta": { "request_id": "req_abc123", "took_ms": 1.23 }
}
```

> **例外**：`/healthz`、`/readyz`、`/docs`、`/redoc`、`/openapi.json`、`/` 路径**不**走 envelope，保持原生形状。SSE 流也不走 envelope。

### 错误码

| Code | HTTP | 含义 |
|------|------|------|
| `E_AUTH_MISSING` | 401 | 未带 token |
| `E_AUTH_INVALID` | 403 | token 错误 |
| `E_RATE_LIMITED` | 429 | 触发限流 |
| `E_VALIDATION` | 400 / 422 | 入参不合法 |
| `E_NOT_FOUND` | 404 | 资源不存在 |
| `E_RISK_HARD_VETO` | 403 | 硬风控阻断 |
| `E_RISK_SOFT_VETO` | 200 | 软风控触发（业务警告）|
| `E_LLM_TIMEOUT` | 504 | LLM 超时 |
| `E_LLM_CIRCUIT_OPEN` | 503 | LLM 熔断器开 |
| `E_DATA_INSUFFICIENT` | 422 | 数据不足 |
| `E_IDEMPOTENT_REPLAY` | 200 | 幂等命中（重放旧响应）|
| `E_INTERNAL` | 500 | 内部错误 |
| `E_SERVICE_UNAVAILABLE` | 503 | 依赖不可用 |

> 完整定义在 `web/errors.py::ErrorCode`。

---

## 端点

### 系统（System）

> 路由文件：`web/routers/system.py`

---

#### `GET /healthz`

K8s liveness 探针 — 进程存活检查。无条件返回 200（K8s 约定：liveness 失败直接杀 pod，因此只在未捕获崩溃时才失败）。

- **鉴权**：无
- **限流**：无
- **Schema**：`include_in_schema=False`

**响应**（200）：
```json
{ "ok": true }
```

---

#### `GET /readyz`

K8s readiness 探针 — 依赖可达检查。运行三项本地探测（memory 目录可写、cache 目录可写、LLM 配置完整），全部通过返回 200，否则 503 + 逐项明细。

- **鉴权**：无
- **限流**：无
- **Schema**：`include_in_schema=False`

**响应**（200 — 全部通过）：
```json
{
  "ok": true,
  "checks": {
    "memory": { "ok": true, "detail": null },
    "cache":  { "ok": true, "detail": null },
    "llm":    { "ok": true, "detail": null }
  }
}
```

**响应**（503 — 某项失败）：
```json
{
  "ok": false,
  "checks": {
    "memory": { "ok": true,  "detail": null },
    "cache":  { "ok": false, "detail": "cache dir not writable: [Errno 13] Permission denied" },
    "llm":    { "ok": true,  "detail": null }
  }
}
```

---

#### `GET /api/v1/system/status`

返回当前运行时状态（LLM provider / model）。

- **鉴权**：无（依赖反向代理）
- **限流**：默认

**响应**（200）：
```json
{
  "status": "ok",
  "llm_provider": "qwen",
  "llm_model": "qwen3.7plus"
}
```

---

#### `GET /api/v1/system/llm-config`

返回当前 LLM 配置信息（masked API key、active provider、可用 provider 列表）。供前端 LLM Key 设置抽屉使用。

- **鉴权**：无（依赖反向代理）
- **限流**：默认

**响应**（200）：
```json
{
  "active_provider": "qwen",
  "api_key_masked": "**************abcd",
  "api_key_env": "DASHSCOPE_API_KEY",
  "api_key_source": "environment",
  "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
  "model": "qwen3.7plus",
  "env_overrides": {
    "ATA_LLM_PROVIDER": true,
    "ATA_LLM_MODEL": true,
    "dotenv_override": false
  },
  "config_note": "process environment overrides .env because python-dotenv loads with override=False",
  "providers": [
    { "id": "minimax",   "name": "MiniMax",   "default_model": "MiniMax-M2.7-highspeed", "api_key_masked": "", "api_key_env": "MINIMAX_API_KEY" },
    { "id": "qwen",      "name": "通义千问",  "default_model": "qwen3.7plus", "api_key_masked": "****abcd", "api_key_env": "QWEN_API_KEY" },
    { "id": "openai",    "name": "OpenAI",    "default_model": "gpt-4o", "api_key_masked": "", "api_key_env": "OPENAI_API_KEY" },
    { "id": "anthropic", "name": "Anthropic", "default_model": "claude-3-5-sonnet", "api_key_masked": "", "api_key_env": "ANTHROPIC_API_KEY" },
    { "id": "deepseek",  "name": "DeepSeek",  "default_model": "deepseek-r1", "api_key_masked": "", "api_key_env": "DEEPSEEK_API_KEY" }
  ]
}
```

> API key 掩码规则：长度 ≤ 4 全掩码（`****`）；> 4 时仅保留末 4 位（`****abcd`）。
> **per-provider 字段（2026-08-08）**：`providers[]` 每项新增 `api_key_masked` / `api_key_env`，
> 表示**该 provider** 的服务端 key 状态（末 4 位掩码 + env 名）；未配置时 `api_key_masked` 为空串、
> `api_key_env` 为候选 env 名（多 env 用 ` or ` 连接）。顶层 `api_key_masked` / `api_key_env` /
> `api_key_source` 保留不变（向后兼容），仅反映 active provider。
> `.env` 不覆盖已存在的进程环境变量；排障时以 `active_provider`、`model`、`api_key_env`、`api_key_source` 为准。

---

#### `GET /api/v1/system/metrics`

Prometheus 抓取端点 — 进程内计数器 + 直方图，输出 text exposition 格式。

- **鉴权**：无（依赖反向代理）
- **限流**：无
- **Schema**：`include_in_schema=False`

**响应**（200）：`text/plain; version=0.0.4`（Prometheus exposition format）

---

#### `POST /api/v1/system/report-error`

接收前端 best-effort 错误上报（`main.js` 的 `showError`），写入应用日志供运维对照。单租户研究控制台无遥测后端；前端忽略失败，端点永不抛错。

- **鉴权**：无（依赖反向代理）
- **限流**：默认

**请求体**：
```json
{
  "message": "前端异常描述（≤500 字符）",
  "source": "错误来源（≤200 字符）",
  "count": 1,
  "ts": "2026-08-08T10:00:00Z"
}
```

**响应**（200）：`{ "ok": true }`

---

### 圆桌（Roundtable）

> 路由文件：`web/console.py`（直接注册在 `app` 上）
> **限流**：所有 `/api/v1/roundtable/*` 端点共享 6 次/分钟/IP

---

#### `GET /api/v1/roundtable/preview`

费用安全预演：分类用户意图 + 展示数据范围，**不调用 LLM**。

**Query 参数**：

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `q` | string | ✅ | 用户问题（≤ 2000 字符）|
| `trade_date` | string | ❌ | 交易日期（ISO 格式 `YYYY-MM-DD`）|

**响应**（200）：
```json
{
  "intent": "sector_analysis",
  "data_scope": { "trade_date": "2026-07-30", "top_n": 10 },
  "preview": "..."
}
```

**错误**：
- 400 — `question_too_long`：问题超过 2000 字符
- 400 — 无效 `trade_date` 格式

---

#### `POST /api/v1/roundtable/run`

提交圆桌问题（chat-first 两步契约第一步）。只负责排队并返回 `conversation_id`，**不直接返回 SSE**。实际圆桌执行发生在 `GET /stream`。

**请求体**（JSON）：

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `message` | string | 与 `q` 二选一 | 用户问题 |
| `q` | string | 与 `message` 二选一 | 用户问题（旧别名，兼容）|
| `conversation_id` | string | ❌ | 会话 ID（不传则自动生成 `conv-xxxxxxxx`）|
| `trade_date` | string | ❌ | 交易日期（ISO 格式）|
| `session_token` | string | ❌ | 会话令牌 |
| `provider` | string | ❌ | LLM provider（也可通过 `X-LLM-Provider` header）|
| `model` | string | ❌ | LLM model（也可通过 `X-LLM-Model` header）|
| `api_key` | string | ❌ | **禁止在 body 中传递**，会返回 400 错误 |
| `live_confirmed` | bool | ❌ | 不再阻塞普通聊天请求 |
| `data_provider` | string | ❌ | 数据准备/工具模型 provider（ADR-0026 双模型；header 优先）|
| `data_model` | string | ❌ | 数据准备/工具模型（非思考；thinking 模型不支持 tool_choice 时由 DataPrep 优先使用）|

**请求 Headers**（可选覆盖 LLM 配置）：

| Header | 说明 |
|--------|------|
| `X-LLM-Provider` | 覆盖 LLM provider |
| `X-LLM-Model` | 覆盖 LLM model |
| `X-LLM-API-Key` | LLM API key（**唯一合法传递方式**）|
| `X-LLM-Data-Provider` | 覆盖数据准备 provider（ADR-0026）|
| `X-LLM-Data-Model` | 覆盖数据准备 model（ADR-0026）|

**响应**（200）：
```json
{
  "conversation_id": "conv-a1b2c3d4",
  "type": "accepted"
}
```

**错误**：
- 400 — `missing q or message`：未提供问题
- 400 — `question_too_long`：问题超过 2000 字符
- 400 — `send api key via X-LLM-API-Key header`：禁止在 body 中传 api_key
- 400 — 无效 `trade_date` 格式

---

#### `GET /api/v1/roundtable/stream`

SSE 流 — 订阅圆桌执行结果（chat-first 两步契约第二步）。后端从内存中取出 `POST /run` 排队的任务并执行，将事件流式推送。

**Query 参数**：

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `conversation_id` | string | ✅ | 由 `/run` 返回的会话 ID |

**响应**：`text/event-stream`（SSE），不走 envelope。

事件类型详见 [SSE 协议](#sse-协议) 章节。

**错误**：未知 / 过期 `conversation_id` 返回单条 `error` 事件后关闭流。

---

#### `POST /api/v1/roundtable/confirm`

确认数据就绪 → 解锁续流（幂等）。

**请求体**（JSON）：

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `session_token` | string | ✅ | 会话令牌 |

**响应**（200 — 确认成功）：
```json
{ "type": "confirmed", "ok": true, "session_token": "..." }
```

**响应**（200 — 数据未就绪）：
```json
{ "type": "locked", "message": "数据准备未就绪或会话已过期 — 请重新提问" }
```

**错误**：
- 400 — `missing session_token`

---

#### `GET /api/v1/roundtable/data-status`

冷缓存构建状态轮询（审计 P1-2，2026-08-10）。前端收到 `data_not_ready` 事件后每 10s 轮询；`ready=true` 表示该交易日缓存已就绪，可带原问题重跑（hot path 快速通过数据准备）。

**Query 参数**：

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `trade_date` | string | ✅ | 交易日 YYYY-MM-DD（`data_not_ready` 事件携带）|

**响应**（envelope `data`）：
```json
{ "ready": false, "cold": true, "trade_date": "2026-08-07", "message": "数据未就绪，正在后台构建" }
```

---

#### `POST /api/v1/roundtable/audit`

数据源审计 — 执行市场扫描 + 数据质量审计，以 SSE 流返回进度和结果。需要 `live_confirmed=true`，同时只允许一个审计运行（互斥锁）。

**请求体**（JSON）：

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `trade_date` | string | ❌ | 交易日期（ISO 格式，默认今天）|
| `live_confirmed` | bool | ✅ | 必须为 `true`，否则返回 locked |

**响应**：`text/event-stream`（SSE），事件序列：
1. `session_meta` — 会话元数据（trade_date）
2. 进度事件 — build_cache 进度转发
3. `data_source` — 数据源审计结果（status / msg / snapshot / items）
4. `audit_complete` — 审计完成标记
5. `error`（异常时）— 错误信息

**错误**：
- 200 — `locked`：`live_confirmed` 不为 true
- 200 — `busy`：已有真实采集正在运行

---

#### `GET /api/v1/roundtable/conversations`

返回对话历史索引（侧面板）。

**响应**（200）：
```json
{ "items": [ ... ] }
```

---

#### `GET /api/v1/roundtable/conversations/{conversation_id}`

获取单条对话的完整消息列表。

**路径参数**：

| 参数 | 类型 | 说明 |
|------|------|------|
| `conversation_id` | string | 会话 ID |

**响应**（200）：
```json
{ "items": [ ... ] }
```

> 未知 ID 返回 `{"items": []}` + 200（非 404）。

---

#### `DELETE /api/v1/roundtable/conversations/{conversation_id}`

删除指定对话。

**路径参数**：

| 参数 | 类型 | 说明 |
|------|------|------|
| `conversation_id` | string | 会话 ID |

**响应**：204 No Content（成功）

**错误**：404 — 对话不存在

---

### 数据（Data）

> 路由文件：`web/routers/data.py` · 前缀 `/api/v1/data`

---

#### `GET /api/v1/data/health`

探测必要数据源并返回可审计的健康报告。包含交易日判定、覆盖率、步骤进度、失败明细。

非交易日行为：当请求日期为周末或 A 股节假日时，报告标记 `data_available=false`，effective trade date 保留为**请求日期**（不静默回退到上一交易日），同时暴露 `previous_session` / `next_session` 供前端提示用户。

**Query 参数**：

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `trade_date` | string | ❌ | 交易日期（ISO 格式，默认今天）|

**响应**（200）：
```json
{
  "requested_date": "2026-07-30",
  "trade_date": "2026-07-30",
  "effective_trade_date": "2026-07-30",
  "overall_status": "ok",
  "data_available": true,
  "top_n": 10,
  "session": {
    "requested_date": "2026-07-30",
    "is_session": true,
    "reason": "regular",
    "previous_session": "2026-07-29",
    "next_session": "2026-07-31"
  },
  "coverage": {
    "daily_probe_rows": 15,
    "daily_coverage_status": "ok",
    "cache_readiness_status": "ready",
    "cache_readiness_score": 100,
    "daily_cache_files": 512,
    "daily_cache_detail": "512/603 个日线缓存覆盖 2026-08-07，目标至少 500 个",
    "news_probe_count": 5,
    "news_ok_count": 5,
    "news_coverage_status": "ok",
    "ticker_news_status": "ok",
    "sector_news_status": "ok"
  },
  "steps": [
    { "idx": 1, "label": "解析交易日", "status": "done", "stat": "2026-07-30" },
    { "idx": 2, "label": "Top 板块", "status": "done", "stat": "" },
    { "idx": 3, "label": "ETF 池", "status": "done", "stat": "15" },
    { "idx": 4, "label": "逐票采集", "status": "done", "stat": "5/5" },
    { "idx": 5, "label": "完成", "status": "done" }
  ],
  "failures": [],
  "probes": { ... }
}
```

> 数据完整性：除代表性探针外, 响应还包含 `cache_readiness` 与 `coverage.cache_readiness_status/cache_readiness_score/daily_cache_files`。逐票日线默认至少要求 500 个覆盖文件（可用 `ATA_CACHE_MIN_DAILY_FILES` 提高），若必需缓存缺失则 `overall_status=insufficient`；覆盖不足但非零则 `overall_status=degraded`，不再因单只日线探针成功而误报 `ok`。
>
> 超时保护：内部每探针 15s 超时，外层 25s 兜底。超时返回 `overall_status=unavailable` + `probe_timed_out=true`。

---

#### `POST /api/v1/data/cache/refresh`

刷新本地数据缓存。需要 `live_confirmed=true`，非交易日自动短路返回。

**请求体**（JSON，可选）：

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `trade_date` | string | ❌ | 今天 | 交易日期（ISO 格式）|
| `cache_days` | int/string | ❌ | 60 | 缓存回溯天数（1-365）|
| `force_news` | bool | ❌ | false | 强制重新采集新闻 |
| `live_confirmed` | bool | ❌ | false | **必须为 true**，否则返回 locked |

**响应**（200 — 成功）：
```json
{
  "type": "ok",
  "trade_date": "2026-07-30",
  "cache_dir": "data/cache",
  "cache_days": 60
}
```

**响应**（200 — 未确认）：
```json
{ "type": "locked", "detail": "cache refresh requires live_confirmed=true" }
```

**响应**（200 — 非交易日）：
```json
{
  "type": "non_trading_day",
  "trade_date": "2026-08-02",
  "reason": "weekend",
  "previous_session": "2026-08-01",
  "next_session": "2026-08-04",
  "data_available": false,
  "detail": "2026-08-02 不是 A 股交易日 (weekend)；..."
}
```

**错误**：
- 400 — `invalid_cache_days`：cache_days 不在 1-365 范围
- 400 — 无效 `trade_date` 格式
- 500 — 缓存刷新内部异常

---

### 记忆（Memory）

> 路由文件：`web/routers/memory.py` · 前缀 `/api/v1/memory`

---

#### `GET /api/v1/memory/decisions`

返回最近存储在 MemoryAgent 中的交易决策记录。

**Query 参数**：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `limit` | int | ❌ | 50 | 返回条数（1-500）|

**响应**（200）：
```json
{
  "items": [ ... ],
  "count": 50
}
```

---

#### `GET /api/v1/memory/conversations`

返回对话分组列表（供历史抽屉使用）。

**响应**（200）：
```json
{ "items": [ ... ] }
```

---

#### `POST /api/v1/memory/summarize`

对最近的记忆分组做全文总结并追加写入 JSONL（`kind="summary"`）。默认要求已配置 LLM；没有 API key、LLM 被禁用或调用失败时直接返回 503，不静默降级。

**Query 参数**：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `max_groups` | int | ❌ | 10 | 最多总结的记忆分组数（1-50）|
| `use_llm` | bool | ❌ | true | true=必须调用 LLM；false=显式离线 deterministic summary（仅用于 CI/smoke 或人工指定）|

**响应**（200）：
```json
{
  "items": [
    {
      "kind": "summary",
      "target_type": "sector",
      "target": "半导体",
      "summary": "...",
      "used_llm": true,
      "entry_count": 3,
      "fingerprint": "abc123def456",
      "created_at": "2026-08-08T10:00:00"
    }
  ],
  "count": 1,
  "used_llm": true
}
```

**错误**：
- 503 — `E_SERVICE_UNAVAILABLE`：未配置 LLM API key、LLM 被禁用、LLM 调用失败或返回空摘要

---

#### `GET /api/v1/memory/summaries`

返回已生成的记忆总结记录（按创建时间倒序）。

**响应**（200）：
```json
{
  "items": [ ... ],
  "count": 1
}
```

---

#### `DELETE /api/v1/memory/clear`

清除记忆数据，可按类型过滤。

**Query 参数**：

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `kinds` | string | ❌ | 逗号分隔的类型列表，如 `decision,decision_event`。不传则清除**所有**记忆行（conversation + decision + decision_event）。|

**响应**（200）：
```json
{
  "removed": 123,
  "kept": 45,
  "per_kind": { "decision": 50, "decision_event": 73 }
}
```

---

### 扫描（Scan）

> 路由文件：`web/routers/scan.py` · 前缀 `/api/v1/scan`

---

#### `GET /api/v1/scan/stream`

实时市场扫描 SSE 流 — 推送扫描进度和结果。每个事件为 `data: {json}\n\n` 帧，生命周期：`start` → 板块/个股进度 → `end` → `stream_close`。

**Query 参数**：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `trade_date` | string | ❌ | 今天 | 交易日期 |
| `top_n` | int | ❌ | 10 | 每板块返回个股数（1-200）|
| `top_sectors` | int | ❌ | 5 | 返回板块数（1-20）|

**响应**：`text/event-stream`（SSE）

```
data: {"event": "start", ...}\n\n
data: {"event": "progress", "sector": "半导体", ...}\n\n
data: {"event": "end", "results": [...]}\n\n
data: {"event": "stream_close"}\n\n
```

**错误**：异常时推送 `{"event": "error", "message": "..."}` 事件后关闭流。

---

### 前端页面（HTML）

> 路由文件：`web/console.py`

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/` | 主页面（base.html）|
| GET | `/console/roundtable` | 圆桌 tab 页面 |
| GET | `/console/etf` | ETF tab 页面 |
| GET | `/console/account` | 账户 tab 页面（兼容旧链接）|
| GET | `/console/risk` | 风控 tab 页面（兼容旧链接）|
| GET | `/console/data` | 数据 tab 页面（兼容旧链接）|
| GET | `/console/review` | 复盘 tab 页面（兼容旧链接）|

> `/console/*` 路径均返回 `base.html`，前端按 path 切换 tab。`include_in_schema=False`。

---

## SSE 协议

### 圆桌流（`GET /api/v1/roundtable/stream`）

`text/event-stream`，不走 envelope。后端将原生圆桌事件经 `_adapt_frontend_events` 翻译为前端渲染格式：

| 事件类型 | 含义 |
|----------|------|
| `conversation_started` | 流开始（含 agents 列表）|
| `round_divider` | 轮次分隔线（round 编号）|
| `thinking_progress` | 意图分析/数据路由实时进度（stage / message）|
| `supervisor_decision` | 主 Agent 派发决策（workers / intent / mode）|
| `data_not_ready` | 冷缓存：数据未就绪，后台构建中（审计 P1-2，前端轮询 data-status 后自动续流）|
| `agent_token` | 某 agent 正文 token 增量（打字机；seat_id / text）|
| `agent_thought` | 某 agent 推理过程（深度思考折叠区；seat_id / text / delta）|
| `agent_evidence` | 角色节点（role / stance / summary / sources / ts / round）|
| `verdict` | 裁定卡（decision / pressure / confidence / votes / sources / reasoning）|
| `final_reply` | 最终回复（summary / recommendations / risk_warnings / action_items / **full_report**：Moderator 完整 Markdown 长报告，保留 `#` 标题结构，前端渲染为 `.full-report`；verdict 卡为摘要条）|
| `error` | 错误（message）|

> 流式与可靠性：SSE 事件带 `id:` 递增序号，服务端按 conversation 缓冲最近 200 条；
> 客户端断线重连（EventSource 自动发 `Last-Event-ID`）时幂等补发未收到事件，**不重跑 LLM**；
> 静默超 25s 发 `:ping` 注释保活连接。

约束：`agent_evidence.sources` 必须包含 `[ev_xxxxx]` 证据 ID 或角色级上下文 ID；Auditor 最终裁定缺少 `final_decision` / `pressure` / `etf_recommendations` 任一字段时，流输出 `error`，不会发送 ETF 推荐或最终裁定卡。

> **verdict.metadata 字段语义（2026-08-10 审计对齐）**：`roundtable_engine` 固定 `"langgraph"`（已从 autogen 迁移，不再写死旧值）；`provider` 回退值为 `"langgraph"`；`rounds=2`（Plan-then-Execute 双轮）；`tokens_total` 为 raw_messages 真实 token_usage 累加（无 trace 时回退调用数×1500 估算）；`tool_calls_total` 为引擎真实工具调用计数（`result.tool_calls_total` 优先，回退 ToolCallRecord 记录）；`data_integrity` 为 `data_status` 中 ok 占比（0.0-1.0，真实口径；无 data_status 时回退 coverage_score/100，再无 → 0.5 中性默认）。

### 扫描流（`GET /api/v1/scan/stream`）

`text/event-stream`，不走 envelope。事件序列：`start` → 板块/个股进度 → `end` → `stream_close`。

### 审计流（`POST /api/v1/roundtable/audit`）

`text/event-stream`，不走 envelope。事件序列：`session_meta` → 进度事件 → `data_source`（审计结果）→ `audit_complete`。

---

## 幂等键

POST 端点支持 `Idempotency-Key` header。相同 key + 相同 payload 在 24 小时内返回缓存响应。

**当前支持**：
- `POST /api/v1/data/cache/refresh`

**推荐用法**：
```bash
curl -X POST \
  -H "Idempotency-Key: $(uuidgen)" \
  -H "Content-Type: application/json" \
  -d '{"live_confirmed": true, "trade_date": "2026-07-30"}' \
  http://127.0.0.1:8766/api/v1/data/cache/refresh
```

实现：`web/idempotency.py`（基于 JSON 文件 + SHA256，24h TTL）

---

## 旧路径重定向

| 旧路径 | 新路径 | 方法 | 状态 |
|--------|--------|------|------|
| `/api/status` | `/api/v1/system/status` | GET | 301 |
| `/api/conversations` | `/api/v1/roundtable/conversations` | GET | 301 |
| `/api/conversations/{id}` | `/api/v1/roundtable/conversations/{id}` | GET | 301 |
| `/api/conversations/{id}` | `/api/v1/roundtable/conversations/{id}` | DELETE | 301 |
| `/api/rt/preview` | `/api/v1/roundtable/preview` | GET | 301 |
| `/api/rt/audit` | `/api/v1/roundtable/audit` | POST | 301 |
| `/api/rt` | `/api/v1/roundtable/run` | POST | 301 |
| `/api/data/health` | `/api/v1/data/health` | GET | 301 |
| `/api/cache/refresh` | `/api/v1/data/cache/refresh` | POST | 301 |
| `/api/memory/decisions` | `/api/v1/memory/decisions` | GET | 301 |
| `/api/memory/conversations` | `/api/v1/memory/conversations` | GET | 301 |

> 6 个月后（2027-01-31）将删除所有 redirect。

---

## 端点汇总

| # | 方法 | 路径 | 说明 | 来源 |
|---|------|------|------|------|
| 1 | GET | `/healthz` | K8s liveness | system.py |
| 2 | GET | `/readyz` | K8s readiness | system.py |
| 3 | GET | `/api/v1/system/status` | 运行时状态 | system.py |
| 4 | GET | `/api/v1/system/llm-config` | LLM 配置 | system.py |
| 5 | GET | `/api/v1/system/metrics` | Prometheus 指标 | system.py |
| 6 | GET | `/api/v1/roundtable/preview` | 圆桌预演（不调 LLM）| console.py |
| 7 | POST | `/api/v1/roundtable/run` | 提交圆桌问题 | console.py |
| 8 | GET | `/api/v1/roundtable/stream` | 圆桌 SSE 流 | console.py |
| 9 | POST | `/api/v1/roundtable/confirm` | 确认数据就绪 | console.py |
| 10 | POST | `/api/v1/roundtable/audit` | 数据源审计（SSE）| console.py |
| 11 | GET | `/api/v1/roundtable/conversations` | 对话列表 | console.py |
| 12 | GET | `/api/v1/roundtable/conversations/{id}` | 单条对话 | console.py |
| 13 | DELETE | `/api/v1/roundtable/conversations/{id}` | 删除对话 | console.py |
| 14 | GET | `/api/v1/data/health` | 数据源健康度探针 | data.py |
| 15 | POST | `/api/v1/data/cache/refresh` | 刷新本地缓存 | data.py |
| 16 | GET | `/api/v1/memory/decisions` | 历史决策记录 | memory.py |
| 17 | GET | `/api/v1/memory/conversations` | 记忆对话 | memory.py |
| 18 | POST | `/api/v1/memory/summarize` | 生成记忆全文总结 | memory.py |
| 19 | GET | `/api/v1/memory/summaries` | 读取记忆总结 | memory.py |
| 20 | DELETE | `/api/v1/memory/clear` | 清除记忆 | memory.py |
| 21 | GET | `/api/v1/scan/stream` | 实时市场扫描（SSE）| scan.py |

**共覆盖 21 个 API 端点**（不含 7 个前端 HTML 页面路由 + 11 个旧路径 301 重定向）。
