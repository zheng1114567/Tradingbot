# ADR-0004: LLM 客户端加重试 + 熔断器

- **状态**：已接受
- **日期**：2026-07-31
- **决策者**：Mavis + author

## 上下文

LLM 调用偶尔超时 / 限流 / 401，当前直接抛异常给上层。缺乏重试和熔断，问题：

- 一次超时 = 整个圆桌失败，没有降级
- 限流（429）跟超时（504）混在一起处理，限流应该退避更久
- 401（key 失效）不该重试，越重试越糟
- 5xx 错误是上游问题，重试有概率好；4xx 业务错误是请求问题，重试无意义
- 没有熔断器，LLM 服务挂掉时会持续打，挂的服务更挂

## 决策

我们在 `src/advanced_trading_agent/llm/client.py` 加两层防护：

**重试层（retry_with_backoff）**

- 指数退避：1s → 2s → 4s → 8s
- jitter：±25%
- 最大尝试：4 次
- 只重试可恢复错误：`Timeout` / `ConnectionError` / `ReadTimeout` / HTTP 429 / 5xx
- 不重试 LLM 业务错误：`BadRequestError`（4xx except 429）/ `ValueError` / `AuthenticationError`（401/403）

**熔断器（CircuitBreaker）**

- 三态：`closed`（正常）/ `open`（熔断）/ `half_open`（探测）
- 阈值：连续 5 次失败 → `open`
- 复位时间：`open` 60s 后转 `half_open`
- `half_open` 放 1 个探测请求：成功 → `closed`，失败 → `open` 再等 60s
- 熔断开启时直接抛 `CircuitOpenError`，不发请求

**配置项**

- `ATA_LLM_CIRCUIT_THRESHOLD`（默认 5）
- `ATA_LLM_CIRCUIT_RESET`（默认 60s）
- `ATA_LLM_RETRY_MAX_ATTEMPTS`（默认 4）

### 替代方案

**方案 A：无限重试 + 固定间隔**（否决）。问题：会把上游打挂，且 401 重试无意义。
**方案 B：只加重试不加熔断**（否决）。问题：上游持续故障时本服务会持续重试，雪崩。
**方案 C：用 tenacity 库**（考虑后采纳）。tenacity 提供 retry + 自定义 exception 分类，熔断器自己实现（更轻量、配置项可控）。最终方案 = tenacity 重试 + 自写 CircuitBreaker（< 60 行）。
**方案 D：把 LLM 调用全交给 langchain 的 RunnableRetry**（否决）。问题：langchain 熔断器配置不够细，且与 autogen 圆桌不兼容（autogen 内部也调 LLM）。

### 影响

- 正面：`llm/client.py` 加 `retry_with_backoff` + `CircuitBreaker`，对上层 API 不变
- 正面：16 个测试覆盖（`tests/test_llm_resilience.py`）—— 重试路径 / 熔断路径 / 4xx 不重试 / 401 不重试 / 熔断恢复
- 正面：配置项 `ATA_LLM_CIRCUIT_THRESHOLD` + `ATA_LLM_CIRCUIT_RESET`
- 正面：0 回归（`test_llm_client.py` 13 个旧测试全过）
- 负面：增加 ~80 行代码 + 1 个新依赖（tenacity）—— 需更新 `requirements.txt`
- 中和：未来切不同 LLM 供应商时只需调整 `retryable_exceptions` 分类
- 同步更新：`CHANGELOG.md`（记 LLM 韧性层）、`requirements.txt`（加 tenacity）、`harness/contracts/api_design_checklist.md`（新增"外部服务必须过熔断"条款）
- 测试策略：跑 `pytest tests/test_llm_resilience.py` + `pytest tests/test_llm_client.py` 必须全过
- 监控指标：prometheus 加 `llm_circuit_state{state="open|closed|half_open"}` + `llm_retry_total{outcome="success|exhausted"}`
