# 加新 API 端点 · 5 步流程

> 适用：给 `src/advanced_trading_agent/web/console.py` 加新 FastAPI 路由。
> 对应规约：[AGENTS.md § 5 必写（加新 API 一行）](../../AGENTS.md)、[§ 6.2 PR](../../AGENTS.md)。
> 检查表：[contracts/api_design_checklist.md](../contracts/api_design_checklist.md)（15 项全过再合并）。
> **必读**：[`harness/AGENT_CONTEXT.md`](../AGENT_CONTEXT.md)（5 分钟项目快照）

- [ ] **1. 定契约**：在 PR 描述里写清路径 + method + 入参 Pydantic 模型 + 出参 Pydantic 模型 + 错误码。**入参禁裸 `dict`，出参必须 `response_model=`**。同步定 `tags` / `summary` / `description`。
- [ ] **2. 实现路由 + 鉴权 + 限流**：在 `web/console.py` 加 `@router.post(...)`；写操作用 `Depends(get_current_user)`，公开端点必须 `# PUBLIC:` 注释 + ADR 审批；`@limiter.limit("30/minute")` 按 IP+user 双维度。
- [ ] **3. 串接下游**：复用 `agents/` / `risk/` / `account/` 现有函数；**禁止直接调 LLM**，必须走 `llm/` 入口；写操作必经 `audit_log.record(...)`。
- [ ] **4. 更新 `docs/API.md`**：加一段『端点 / 入参示例 / 出参示例 / curl / 错误码』；同步 `CHANGELOG.md` 写 `Added: <METHOD> <path>`；免责声明见 `docs/LAUNCH.md § P0-1`。
- [ ] **5. PR 自检 + 测试**：跑 `pytest -m "not live and not network" tests/test_web.py`；curl 烟测一遍（200/4xx/5xx 各一次）；PR 描述按 `.github/PULL_REQUEST_TEMPLATE.md` 4 段填齐；CI 绿再合。
