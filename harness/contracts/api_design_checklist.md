# API 设计检查表

> 加新 FastAPI 端点前过一遍。覆盖鉴权、限流、可观测、文档、风险披露。
> 对应规约：[AGENTS.md § 5 必写](../../AGENTS.md)（新加 API 一行）、[§ 6.2 PR](../../AGENTS.md)。

- [ ] **Pydantic 入参**：`request: BaseModel` 子类 + `Field(..., description=...)`，禁裸 `dict` / `Any`
- [ ] **Pydantic 出参**：`response_model=...` 显式声明，禁用 `dict` 返回
- [ ] **路径与命名**：RESTful 风格（`POST /v1/...`），小写复数（`/pools`、`/decisions`）
- [ ] **鉴权**：从 `Depends(get_current_user)` 拿身份；公开端点显式注释 `# PUBLIC:` 并经 ADR 审批
- [ ] **限流**：`slowapi` 装饰器或中间件，按 IP + user 双维度；超限返回 `429`
- [ ] **错误码统一**：4xx 用 `HTTPException(status_code=..., detail={"code": "E_XXX", "msg": ...})`
- [ ] **OpenAPI 元数据**：`tags` / `summary` / `description` / `responses` 全部填，方便 `/docs` 自动出文档
- [ ] **审计日志**：写操作必须 `audit_log.record(action, user, payload_hash)`，异步队列也行但不能丢
- [ ] **免责声明**：研究辅助接口必须在响应里带 `disclaimer` 字段，文案参考 `docs/LAUNCH.md § P0-1`
- [ ] **不暴露内部细节**：禁止回显 stacktrace / 原始 exception message，统一 `code: "E_INTERNAL"`
- [ ] **不接实盘**：路径名 / 响应字段禁出现 `order_id` / `broker` / `real_*`；paper 字段走 `paper_*` 前缀
- [ ] **改硬风控不暴露写接口**：硬风控结果只读，写操作必须经过 `risk/hard_risk.py` 的白名单函数
- [ ] **更新 `docs/API.md`**：新端点 + 入参示例 + curl 示例（按 § 5 必写项）
- [ ] **更新 `CHANGELOG.md`**：`Added: <method> <path>` 一行
- [ ] **PR 走模板**：`.github/PULL_REQUEST_TEMPLATE.md` 的 4 段（为什么 / 改了什么 / 怎么测 / 风险）全填
