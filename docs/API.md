# 钱盾 · 圆桌 · API 文档

> 版本：v0.3.0 · 最后更新：2026-07-31
> 基础 URL：`http://127.0.0.1:8766`
> 鉴权：除 `/healthz` `/readyz` `/docs` `/redoc` `/openapi.json` `/` 外，所有 `/api/*` 需 `Authorization: Bearer $ATA_WEB_AUTH_TOKEN`

## 响应格式

### 成功
```json
{
  "ok": true,
  "data": { ... },
  "meta": { "request_id": "req_abc123", "took_ms": 12.34 }
}
```

### 失败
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

> 注：`/healthz` `/readyz` `/docs` `/redoc` `/openapi.json` `/` 路径**不**走 envelope，保持原生形状。

## 错误码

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

## 端点

### 系统

| 方法 | 路径 | 说明 | 鉴权 |
|------|------|------|------|
| GET | `/healthz` | K8s liveness（进程活）| no |
| GET | `/readyz` | K8s readiness（依赖可达）| no |
| GET | `/openapi.json` | OpenAPI schema | no |
| GET | `/docs` | Swagger UI | no |
| GET | `/redoc` | ReDoc UI | no |
| GET | `/api/v1/system/status` | 运行时 provider / model | yes |
| GET | `/api/v1/system/metrics` | Prometheus 指标 | yes |

`/api/v1/system/status` 响应：
```json
{
  "provider": "qwen",
  "model": "qwen-flash",
  "version": "0.3.0",
  "uptime_seconds": 1234.5
}
```

`/api/v1/system/metrics` 响应：text/plain (Prometheus exposition format)

### 圆桌

| 方法 | 路径 | 说明 | 限流 |
|------|------|------|------|
| GET | `/api/v1/roundtable/preview?q=...&trade_date=...` | 圆桌预演（不调 LLM）| rt (6/min) |
| POST | `/api/v1/roundtable/run` | 真圆桌流式对话 | rt (6/min) |
| POST | `/api/v1/roundtable/audit` | 数据源审计 | rt (6/min) |
| GET | `/api/v1/roundtable/conversations` | 对话列表 | default |
| GET | `/api/v1/roundtable/conversations/{id}` | 单条对话 | default |
| DELETE | `/api/v1/roundtable/conversations/{id}` | 删对话 | default |

`/api/v1/roundtable/run` 请求：
```json
{
  "q": "半导体为什么最近强势",
  "trade_date": "2026-07-30",
  "conversation_id": "conv_abc123",
  "live_confirmed": true
}
```

响应是 SSE stream（text/event-stream），**不**走 envelope。事件类型见 `templates/base.html` 的 SSE 协议。

### 账户 / 持仓

| 方法 | 路径 | 说明 | 鉴权 |
|------|------|------|------|
| GET | `/api/v1/portfolio/account` | 账户快照（现金/市值/PnL）| yes |
| GET | `/api/v1/portfolio/positions` | 持仓列表（按市值降序）| yes |
| GET | `/api/v1/portfolio/orders` | 订单列表 | yes |
| POST | `/api/v1/portfolio/orders` | 提交纸面订单 | yes（**支持 Idempotency-Key**）|
| GET | `/api/v1/portfolio/pnl` | 按持仓拆分 + 总 PnL | yes |

### 风控

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/v1/risk/current` | 实时账户级风险状态（含每票配置、cash ratio、硬风控上限） |
| GET | `/api/v1/risk/snapshot` | **v5 新增** — 综合风险分（0-100，数字越大越危险）+ 5 项风控指标（单票仓位 / 行业集中度 / 估值分位 / 止损线 / 单日最大回撤），供前端侧栏风控仪表盘使用。估值分位从 `data_agent.local_cache` 的 `sector_scan` 缓存读取；缺失时 `value=null` + `status="none"`，不编造数据。 |

### 数据

| 方法 | 路径 | 说明 | 限流 |
|------|------|------|------|
| GET | `/api/v1/data/health` | 数据源健康度探针 | default |
| POST | `/api/v1/data/cache/refresh` | 刷新本地缓存 | default（**支持 Idempotency-Key**）|

### 记忆

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/v1/memory/decisions` | 历史决策记录 |
| GET | `/api/v1/memory/conversations` | 记忆对话 |

## 旧路径重定向

| 旧 | 新 | 状态 |
|----|----|------|
| `/api/status` | `/api/v1/system/status` | 301 |
| `/api/conversations` | `/api/v1/roundtable/conversations` | 301 |
| `/api/conversations/{id}` | `/api/v1/roundtable/conversations/{id}` | 301 |
| `/api/rt/preview` | `/api/v1/roundtable/preview` | 301 |
| `/api/rt` | `/api/v1/roundtable/run` | 301 |
| `/api/rt/audit` | `/api/v1/roundtable/audit` | 301 |
| `/api/account` | `/api/v1/portfolio/account` | 301 |
| `/api/positions` | `/api/v1/portfolio/positions` | 301 |
| `/api/orders` | `/api/v1/portfolio/orders` | 301 |
| `/api/pnl` | `/api/v1/portfolio/pnl` | 301 |
| `/api/risk/current` | `/api/v1/risk/current` | 301 |
| `/api/data/health` | `/api/v1/data/health` | 301 |
| `/api/cache/refresh` | `/api/v1/data/cache/refresh` | 301 |
| `/api/memory/decisions` | `/api/v1/memory/decisions` | 301 |
| `/api/memory/conversations` | `/api/v1/memory/conversations` | 301 |
| `/api/health` | (已删除，与 /healthz 重复) | — |

> 6 个月后（2027-01-31）将删除所有 redirect。

## 幂等键

POST 端点支持 `Idempotency-Key` header。相同 key + 相同 payload 在 24 小时内返回缓存响应。

**当前支持**：
- `POST /api/v1/portfolio/orders`
- `POST /api/v1/data/cache/refresh`

**推荐用法**：
```bash
curl -X POST \
  -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: $(uuidgen)" \
  /api/v1/data/cache/refresh
```

实现：`web/idempotency.py`（基于 JSON 文件 + SHA256，24h TTL）

## 限流

| 端点类别 | 限制 |
|---------|------|
| 默认 | 60 次/分钟/IP |
| 贵端点（`/api/v1/roundtable/*`）| 6 次/分钟/IP |

触发限流时返回 `E_RATE_LIMITED` (HTTP 429)，并带 `Retry-After` header。

## 鉴权

**Header**：
- `Authorization: Bearer <ATA_WEB_AUTH_TOKEN>`
- 或 `X-ATA-Web-Auth-Token: <ATA_WEB_AUTH_TOKEN>`
- 或 cookie `ata_web_auth_token=<ATA_WEB_AUTH_TOKEN>`

**未配置 token 时**：
- loopback 访问（127.0.0.1 / localhost / ::1）→ 直接放行
- 远程访问 → 返回 `E_AUTH_INVALID` (HTTP 403)

**配置错误 token 时**：
- 所有 `/api/*` 访问都需 valid token，否则 `E_AUTH_MISSING` (HTTP 401)

## 限流（细节）

实现：`web/security.py::RateLimiter`（基于 IP + 路径家族）
- 失败响应含 `Retry-After` header
- 记录到 `/api/v1/system/metrics` 的 `rate_limit_drops_total` 计数器

## SSE 协议（圆桌流式响应）

`/api/v1/roundtable/run` 返回 SSE stream，**不**走 envelope。事件类型：

| event | 含义 |
|-------|------|
| `start` | 流开始（含 conversation_id）|
| `session_meta` | 上下文（trade_date / conversation_id）|
| `intent_meta` | 路线判定（intent / ticker / sector / data_scope / route）|
| `data_start` | 数据采集开始（data_scope）|
| `data_source` | 数据源回执（items / msg）|
| `evidence_kpi` | **v5 新增** — 8 KPI 证据网格（领涨板块/涨停家数/主力净流入/板块新闻/北向资金/龙虎榜/涨跌停比/数据覆盖），由 `_evidence_kpi_from_data_items` 从 data_source.items 派生 |
| `agent_speak` | 单个 Agent 发言（含 agent / content）|
| `agent_done` | Agent 结束发言 |
| `market_hotspot_data` | 热点数据（top_sectors / etf_pool_size）|
| `etf_recommendation` | ETF 推荐（items / disclaimer / fallback）|
| `verdict` | 最终裁定（text / metadata）|
| `data_quality` | 数据质量快照（snapshot）|
| `audit_complete` | 数据源审计完成 |
| `error` | 错误（含 message）|

## 启动

```bash
# 设置必填 env
export ATA_WEB_AUTH_TOKEN="$(openssl rand -hex 32)"
export DASHSCOPE_API_KEY="..."  # 或 DEEPSEEK_API_KEY / OPENAI_API_KEY

# 起服务
python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766

# 验证
curl http://127.0.0.1:8766/healthz
curl http://127.0.0.1:8766/readyz
curl -H "Authorization: Bearer $ATA_WEB_AUTH_TOKEN" http://127.0.0.1:8766/api/v1/system/status
```
