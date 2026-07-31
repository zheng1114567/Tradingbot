# ADR-0002: API 路径加 /v1/ 命名空间

- **状态**：已接受
- **日期**：2026-07-31
- **决策者**：Mavis + author

## 上下文

现有 16 个 API 路径命名风格不统一（`/api/rt`、`/api/account`、`/api/risk/current` 等），无版本号，升级即破坏客户端。具体问题：

- 资源名混杂（`/api/rt/audit` vs `/api/risk/current` vs `/api/positions`）
- 没有版本号，无法在不停机的情况下发布破坏性变更
- 响应格式不统一（部分返回 list、部分返回 dict 套 `data` 字段）
- 错误码裸字符串（`{"error": "invalid token"}`）而不是结构化错误
- 幂等性缺失：POST `/api/orders` 被网络重试会重复下单

涉及的规约条目：[AGENTS.md § 5 必写 - 改端点 → 更新 API 文档](../../AGENTS.md)。

## 决策

我们将所有 `/api/*` 改为 `/api/v1/*`，资源名规范化（roundtable / portfolio / risk / data / memory / system）：

- 旧路径 301 redirect 到 v1 路径，保留 6 个月
- 6 个月后（2027-01-31）删除旧路径
- 启用 OpenAPI 文档（`/docs` `/redoc` `/openapi.json`）
- 统一响应格式中间件：`{ok: true, data: ..., meta: ...}` 成功 / `{ok: false, error: {code, message, detail}, meta: ...}` 失败
- 错误码体系：12 种 `E_XXX` 错误码（`E_AUTH_REQUIRED` / `E_AUTH_INVALID` / `E_RATE_LIMITED` / `E_NOT_FOUND` / `E_BAD_REQUEST` / `E_INTERNAL` / ...）
- 幂等键：所有 POST 端点支持 `Idempotency-Key` header，24h TTL 缓存响应

### 替代方案

**方案 A：URL 路径不加版本号，靠 `Accept: application/vnd.ata.v1+json` 协商**（否决）。问题：浏览器 / curl 默认 Accept 难控制；调试不友好。
**方案 B：直接换路径，不留旧路径兼容期**（否决）。问题：内部脚本 + 旧文档会瞬间全挂，违反 § 3.1 变更可追溯。改为 6 个月 redirect 期。
**方案 C：保留旧路径，不发 v1**（否决）。问题：永远没法做破坏性改进。

### 影响

- 正面：16 个端点改路径 + 16 个旧路径 redirect = 32 处端点变更一次性落地
- 正面：统一响应格式 + 错误码体系让前端可以写通用拦截器
- 正面：幂等键让 POST `/api/v1/orders` 网络重试安全
- 负面：旧调用方需要在 6 个月内切到 v1（影响：内部脚本 × 约 5 个）
- 中和：301 redirect 让旧脚本"自动"切到 v1，但 client 侧仍需改写
- 同步更新：`docs/API.md`（全量文档化 32 个端点）、`README.md` 架构图、CHANGELOG
- 测试策略：`tests/test_api_v1_routes.py` 覆盖所有 32 个端点路径 + 旧路径 redirect
- 监控指标：CI 跑 `pytest -m "not live and not network"`，包含 `test_api_v1_routes`
