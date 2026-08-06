# 钱盾 · 圆桌 · 安全代码审查报告

> 日期: 2026-08-05  
> 范围: `src/advanced_trading_agent/`、`tests/`、`.github/workflows/`、部署与 API 文档  
> 约束: 不改硬风控、策略决策、数据源选择；不新增数据采集 timeout；仅做最小安全补丁

## 0. 执行摘要

本次按 SAST + 轻量 DAST + FastAPI 安全基线 + Claude Code Security Review 思路完成审查。结论:

- 未发现 SQL 注入、命令注入、`eval/exec`、`yaml.load`、pickle 反序列化、任意文件下载等高危代码模式。
- 已修复/验证 21 个安全问题: v1 圆桌接口限流缺口、Host 头白名单、请求体大小限制、API 文档残留内置 Bearer token 口径、公开 JSON/SSE 异常信息脱敏、前端第三方字体外链与 CSP 不一致、数据采集/扫描昂贵路径限流缺口、报告/测试中的真实形态 API key 指纹残留、Starlette 安全修复下限未显式声明、counterfactual endpoint 畸形 JSON 输入校验缺口、counterfactual endpoint 未纳入昂贵接口限流、破坏性写接口缺少应用层写入频率保护、LLM provider 异常日志缺少 secret 脱敏、前端动态 class 属性未统一收口、legacy 写入重定向未进入 write 限流族、Web console handler 异常日志缺少 secret 脱敏、非 Web 业务模块原始异常日志缺少统一脱敏兜底、cache refresh 采集窗口参数缺少边界校验、圆桌问题文本缺少长度上限、raw order 解锁后非法 intent 冒成 500、Live 数据/写接口 `trade_date` 缺少格式校验。
- 确认 2 个部署型风险: 项目无内置鉴权、OpenAPI/docs/metrics 公开；这与 v7 设计一致，但生产必须由反向代理兜底。
- API Key 自动保存到 localStorage 是当前产品取舍，用户已确认保留；本报告仅标为接受风险。
- 外部数据源请求中存在一个无 timeout 的慢源风险，但用户明确要求不要加 timeout，因此不修改，仅建议后续做可配置超时/取消。

参考的外部方法:

- Anthropic Claude Code `/security-review`: 在项目目录内运行安全分析，检查常见漏洞模式。
- `anthropics/claude-code-security-review`: GitHub Action，面向 PR 做上下文安全审查和降噪。
- Claude Code Action 安全文档: 强调最小权限、不要让不可信 PR head 在高权限 workflow 根目录执行、警惕 prompt injection。

## 1. 方法

### 1.1 本地技能与基线

- 使用本地 `security-best-practices` skill 的 FastAPI 安全规范。
- 重点检查:
  - FastAPI docs / CORS / Host / proxy header / CSRF-like same-origin 防护
  - auth/authz 边界
  - request validation / excessive data exposure
  - StaticFiles / FileResponse / redirects
  - SQL / OS command / unsafe deserialization / SSRF
  - dependency / secret scanning / CI controls

### 1.2 SAST

执行内容:

- `rg` 扫描危险 sink: `eval(`、`exec(`、`shell=True`、`os.system`、`subprocess`、`yaml.load`、`pickle`、`FileResponse`、`RedirectResponse`、`requests/httpx/urllib`。
- `rg` 扫描 secret pattern: `sk-...`、AWS key、private key、GitHub token 等。
- `ruff check .`。
- `python -m pip check`。

结果:

- 无 `eval/exec/shell=True/yaml.load/pickle` 命中。
- repo secret pattern 当前未命中真实或假 key 字面量；`.env` 本机配置另见接受风险。
- CI 已有 gitleaks job: `.github/workflows/ci.yml`。
- 当前环境无 Bandit / pip-audit / semgrep，尝试临时工具 venv 受本机策略限制未执行；后续建议在 CI 增加。

### 1.3 轻量 DAST

使用 FastAPI `TestClient` 做黑盒式验证:

- `GET /`、`/docs`、`/openapi.json`、`/api/v1/system/status`、`/api/v1/system/metrics`。
- cross-origin `POST /api/v1/roundtable/run`。
- 连续请求 `/api/v1/roundtable/run` 和 legacy `/api/rt` 验证限流。

主要结果:

- 安全响应头存在: CSP、`X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`。
- cross-origin unsafe POST 返回 403。
- 修复前新 v1 圆桌路径连续 8 次 POST 均未 429；legacy `/api/rt` 第 7 次返回 429。
- 修复后 v1 圆桌路径进入同一 `rt` 限流族。
- 追加验证 Host 白名单与 `Content-Length` 请求体大小限制。

## 2. 已修复

### QD-SEC-001: v1 圆桌昂贵接口未进入 rt 限流

- Rule ID: FASTAPI-LIMITS-001
- Severity: High if directly exposed; Medium under intended loopback + reverse proxy deployment
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/web/console.py:252-260`
  - `src/advanced_trading_agent/web/security.py:76-102`
  - TestClient DAST: `POST /api/v1/roundtable/run` 连续 7 次
  - `tests/test_console_web.py::test_v1_roundtable_run_uses_rt_rate_limit`
- Evidence:
  - 修复前中间件只检查 `request.url.path.startswith("/api/rt")`，新路径 `/api/v1/roundtable/run` 不命中。
  - DAST 复现: 连续 8 次 POST `/api/v1/roundtable/run` 均为 200；legacy `/api/rt` 第 7 次为 429。
  - 修复后 `RT_PATHS` 覆盖 legacy 和 v1 roundtable preview/run/audit。
- Impact:
  - 如果服务被错误暴露或反向代理未做严格鉴权，攻击者可重复触发 LLM 圆桌/审计路径，造成成本消耗和资源占用。
- Fix:
  - 将昂贵接口路径集中到 `RateLimiter.RT_PATHS`。
  - 中间件用 `request.url.path in _RATE_LIMITER.RT_PATHS` 判断。
  - DAST 验证: v1 roundtable 第 7 次请求返回 429。
- Mitigation:
  - 反向代理继续保留 Basic Auth / OIDC / mTLS。
  - 多实例部署时改 Redis / edge rate limit。
- False positive notes:
  - 这是确定问题，已由 DAST 复现并修复。

### QD-SEC-006: 缺少 Host 头白名单

- Rule ID: FASTAPI-DEPLOY-003 / TrustedHost
- Severity: Medium; High if reverse proxy misconfigured or service exposed
- Status: Fixed / verified in current worktree
- Location:
  - `src/advanced_trading_agent/web/console.py:39`
  - `src/advanced_trading_agent/web/console.py:91-102`
  - TestClient DAST: `GET /healthz` with `Host: evil.example.com`
  - `tests/test_console_web.py::test_trusted_host_rejects_unknown_host`
- Evidence:
  - 当前代码引入 `TrustedHostMiddleware`。
  - 默认允许 `127.0.0.1, ::1, localhost, testclient, testserver`。
  - 生产可通过 `ATA_ALLOWED_HOSTS` 注入真实域名。
- Impact:
  - 如果缺少 Host 白名单，错误部署或直接暴露时可能放大 Host header spoofing 风险，影响外部 URL 生成、代理规则和日志归因。
- Fix:
  - `app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(_ALLOWED_HOSTS))`。
  - DAST 验证未知 Host 返回 400。
- Mitigation:
  - 生产反向代理继续设置并校验 `Host`，应用层白名单作为兜底。

### QD-SEC-007: 请求体大小缺少应用层兜底限制

- Rule ID: FASTAPI-LIMITS-002
- Severity: Medium
- Status: Fixed / verified in current worktree
- Location:
  - `src/advanced_trading_agent/web/console.py:131-160`
  - TestClient DAST: `Content-Length=1_048_577`
  - `tests/test_console_web.py::test_body_size_limit_rejects_oversized_content_length`
- Evidence:
  - 当前代码在 handler 解析 body 前检查 `Content-Length`。
  - 默认阈值为 `1_048_576` bytes，可通过 `ATA_MAX_BODY_BYTES` 调整。
- Impact:
  - 如果反向代理被绕过或未配置 body limit，大请求可能造成内存/CPU 资源消耗。
- Fix:
  - 新增 `_BodySizeLimitMiddleware`，超过阈值返回 413。
  - DAST 验证 `Content-Length=1_048_577` 返回 413。
- Mitigation:
  - 反向代理仍应配置 `client_max_body_size` / 等价限制；应用层只是第二道防线。

### QD-SEC-008: API 文档残留 v7 以前 Bearer token 示例

- Rule ID: FASTAPI-DOCS-001
- Severity: Low, but can cause insecure deployment assumptions
- Status: Fixed
- Location:
  - `docs/API.md:35-38`
  - `docs/API.md:57-65`
  - `docs/API.md:164-168`
  - `docs/API.md:230-233`
- Evidence:
  - 文档顶部已说明 v7 无内置 token，但旧示例仍包含 `Authorization: Bearer $TOKEN` / `$ATA_WEB_AUTH_TOKEN`。
- Impact:
  - 部署人员可能误以为应用层仍有内置 token gate，从而遗漏反向代理鉴权。
- Fix:
  - 删除 Bearer 示例。
  - 将“鉴权 yes/no”改为“生产访问控制”，明确由代理层鉴权或限制访问。

### QD-SEC-009: 公开 JSON/SSE 错误事件直接回显异常字符串

- Rule ID: FASTAPI-RESP-002 / SECRET-HANDLING-001
- Severity: Medium
- Status: Fixed / verified in current worktree
- Location:
  - `src/advanced_trading_agent/web/security.py:37-68`
  - `src/advanced_trading_agent/web/console.py:1730-1741`
  - `src/advanced_trading_agent/web/console.py:2745-2751`
  - `src/advanced_trading_agent/web/console.py:3069`
  - `src/advanced_trading_agent/web/console.py:3137`
  - `src/advanced_trading_agent/web/console.py:3626`
  - `src/advanced_trading_agent/web/console.py:3904-3911`
  - `src/advanced_trading_agent/web/console.py:3995`
  - `tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values`
  - `tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets`
  - `tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets`
- Evidence:
  - 修复前数据审计 SSE、roundtable worker SSE、cache refresh JSON、scan stream SSE、counterfactual JSON、readiness/detail 等路径直接使用 `str(exc)`、`str(e)` 或 `f"...{exc}"` / `f"...{e}"`。
  - provider SDK 异常、代理错误或调试异常有可能包含 `Authorization`、`X-LLM-API-Key`、`OPENAI_API_KEY=...`、`sk-...` 等请求摘要。
- Impact:
  - 如果上游异常包含密钥样式字符串，前端响应、SSE 事件或浏览器日志可能回显敏感值。
- Fix:
  - 新增 `safe_error_message()`，覆盖 `Authorization`、Bearer token、`X-LLM-API-Key`、常见 provider API key 名称和裸 `sk-...` token。
  - 将公开 JSON/SSE 错误 payload 改为使用脱敏后的消息。
  - 公开响应不再回显原始异常；服务端 handler 日志脱敏另见 `QD-SEC-020`。
- Verification:
  - `pytest -q tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets`
  - DAST: body 携带合成 `sk-` 风格测试密钥返回 400 且响应不包含该 secret。
  - 新进程 DAST 四件套仍通过: v1 第 7 次 429、恶意 Host 400、超大 body 413、body API key 不回显。

### QD-SEC-010: 模板加载第三方 Google Fonts 但 CSP 未放行

- Rule ID: JS-SUPPLY-001 / JS-CSP-001
- Severity: Low
- Status: Fixed / verified in current worktree
- Location:
  - `src/advanced_trading_agent/web/templates/base.html:8-10` (修复前)
  - `src/advanced_trading_agent/web/console.py:232-239`
  - `tests/test_web_ui.py::test_home_page_includes_tab_nav_and_etf_eval`
- Evidence:
  - 修复前模板包含 `https://fonts.googleapis.com` / `https://fonts.gstatic.com` 外链。
  - 应用 CSP 仍为 `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; ...`，未放行外部字体/样式域。
- Impact:
  - 浏览器会按 CSP 拦截字体样式请求，造成运行时 CSP violation；如果后续为修字体直接放宽 CSP，会扩大第三方供应链和跟踪面。
- Fix:
  - 删除 Google Fonts `preconnect` 和 stylesheet 外链，保留本地 CSS 与系统字体 fallback。
  - 新增首页回归断言: 响应 body/CSP 均不包含 `fonts.googleapis.com` / `fonts.gstatic.com`，且 `script-src 'self'` 保持存在。
- Verification:
  - `pytest -q tests/test_web_ui.py::test_home_page_includes_tab_nav_and_etf_eval`
  - 固定字符串扫描确认无 Google Fonts、外部 script、`unsafe-eval`、`postMessage` 命中。

### QD-SEC-011: 数据采集 / 扫描昂贵路径未进入限流矩阵

- Rule ID: FASTAPI-LIMITS-003
- Severity: Medium; High if service is exposed without reverse-proxy auth
- Status: Fixed / verified in current worktree
- Location:
  - `src/advanced_trading_agent/web/security.py:115-153`
  - `src/advanced_trading_agent/web/console.py:303-310`
  - `tests/test_console_web.py::test_cache_refresh_uses_data_rate_limit`
  - `tests/test_console_web.py::test_legacy_cache_refresh_redirect_uses_data_rate_limit`
- Evidence:
  - 修复前 `_security_middleware` 只检查 `RateLimiter.RT_PATHS`，覆盖 roundtable preview/run/audit。
  - `/api/v1/data/cache/refresh` 会触发本地缓存构建和上游供应商采集；legacy `/api/cache/refresh` 会重定向进入同一功能；`/api/v1/scan/stream` 可触发扫描流，属于昂贵路径，但不在限流矩阵内。
- Impact:
  - 如果服务被错误暴露或代理鉴权/限流失效，攻击者可重复触发数据采集/扫描，造成资源占用、供应商侧压力和本机 I/O 消耗。
- Fix:
  - 新增 `RateLimiter.DATA_PATHS` 与 `LIMITED_PATHS`，将 `/api/v1/data/cache/refresh`、legacy `/api/cache/refresh`、`/api/v1/scan/stream` 纳入 `data` 限流族。
  - `data` 限流保持 6 calls/min/IP，不新增上游 request timeout，不改变数据源选择或采集逻辑。
  - middleware 改为检查 `_RATE_LIMITER.LIMITED_PATHS`。
- Verification:
  - `pytest -q tests/test_console_web.py::test_cache_refresh_uses_data_rate_limit`
  - TestClient DAST: `/api/v1/data/cache/refresh` 连续请求状态 `[200,200,200,200,200,200,429]`。
  - Regression: legacy `/api/cache/refresh` redirect endpoint 第 7 次请求返回 429。

### QD-SEC-012: 报告/测试保留真实形态 API key 指纹

- Rule ID: General secret hygiene
- Severity: Critical if the key is still valid; Medium after redaction because rotation remains an external action
- Status: Fixed in repo files; external key rotation still required if the original `.env` key was valid
- Location:
  - `docs/security/audit-2026-08-05.md`
  - `docs/security/compare-audits-2026-08-05.md`
  - `tests/test_preflight_check.py`
- Evidence:
  - 轻量 secret scan 发现历史报告和 preflight 测试样本中保留了真实形态的 DeepSeek key 指纹。
- Impact:
  - 即使 `.env` 未被 git 跟踪，报告或测试若复制真实形态 key，会扩大本机/备份/协作环境中的泄露面。
- Fix:
  - 报告中的值改为 `<redacted-deepseek-api-key>`。
  - preflight 测试改用 `FAKE_DEEPSEEK_KEY` / `FAKE_ANTHROPIC_KEY` 常量；DeepSeek 样本保留 `sk-` 形态以覆盖 strict key-shape 检查，但明确为 `TESTONLY` 假值。
- Verification:
  - `rg -n "<old-deepseek-fingerprint-redacted>|<old-anthropic-test-fingerprint-redacted>" . --glob '!**/__pycache__/**' --glob '!scripts/_scratch/**'` -> no matches
  - `pytest -q tests/test_preflight_check.py tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets` -> `12 passed, 1 warning`

### QD-SEC-013: Starlette 安全修复下限未显式声明

- Rule ID: FASTAPI-SUPPLY-001
- Severity: Low
- Status: Fixed
- Location:
  - `pyproject.toml:29-31`
  - `src/advanced_trading_agent/web/console.py:164`
- Evidence:
  - `pyproject.toml` 只声明 `fastapi>=0.111.0` / `uvicorn>=0.30.0`，没有显式约束 Starlette 安全修复下限。
  - Web console 使用 `StaticFiles(directory=str(static_dir))` 服务本地静态资源；当前没有用户可控 `FileResponse`、`UploadFile`、`request.form()` 或 multipart 路径。
  - 当前 `.venv` 采样: `fastapi==0.141.1`、`starlette==1.3.1`、`python-multipart=NOT_INSTALLED`。
  - `requirements.lock` 已固定 `starlette==0.52.1`，高于 `0.49.1` 安全下限；因此本轮不重生成锁文件。
- Impact:
  - 当前运行环境已高于参考修复线，但新环境若解析到旧 FastAPI/Starlette 组合，可能重新引入 Starlette 文件服务 / multipart 历史 DoS 或路径风险。
- Fix:
  - 在 `pyproject.toml` 显式加入 `starlette>=0.49.1`，与参考的 Starlette `FileResponse` Range-header DoS 修复线对齐。
- Verification:
  - `python -m pip check` -> no broken requirements
  - `tomllib` 解析 `pyproject.toml` -> `starlette_declared=True`
  - `Select-String requirements.lock '^starlette'` -> `starlette==0.52.1`
  - `ruff check tests/test_preflight_check.py tests/test_console_web.py src/advanced_trading_agent/web/security.py` -> `All checks passed!`

### QD-SEC-014: Counterfactual endpoint 对合法但畸形 JSON 缺少输入校验

- Rule ID: FASTAPI-VALID-001
- Severity: Low
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/web/console.py:3872-3921`
  - `tests/test_console_web.py:2215-2244`
- Evidence:
  - `POST /api/v1/simulator/counterfactual` 原先只处理 invalid JSON 文本；当 body 是合法 JSON 但不是 object 时会对 list 调用 `.get()`。
  - `unit_shares` 直接 `int(...)` 转换，非整数字符串会触发未预期异常并进入 500。
- Impact:
  - 攻击者或错误客户端可用畸形请求制造 500 噪声，扩大公开错误响应和服务可观测性压力；虽然已有异常脱敏，但输入边界应 fail closed 为 400。
- Fix:
  - route 入口新增 JSON object 类型校验。
  - `unit_shares` 新增正整数校验，非法值返回 `invalid_unit_shares` 400。
  - 不修改 simulator 核心算法、数据源、硬风控或正常成功路径。
- Verification:
  - `pytest -q tests/test_console_web.py::test_simulator_counterfactual_error_envelope_carries_detail tests/test_console_web.py::test_simulator_counterfactual_rejects_non_object_json_body tests/test_console_web.py::test_simulator_counterfactual_rejects_invalid_unit_shares tests/test_console_web.py::test_simulator_counterfactual_success_envelope_wraps_result` -> `4 passed, 1 warning`
  - `ruff check src/advanced_trading_agent/web/console.py tests/test_console_web.py` -> `All checks passed!`

### QD-SEC-015: Counterfactual endpoint 未纳入昂贵接口限流

- Rule ID: FASTAPI-LIMITS-001
- Severity: Medium if exposed without proxy controls; Low under intended loopback deployment
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/web/security.py:134-142`
  - `tests/test_console_web.py:1405-1428`
  - `src/advanced_trading_agent/simulator/counterfactual.py:57-74`
- Evidence:
  - `run_counterfactual()` 会读取 memory 并通过 `route_to_vendor("get_daily", ...)` 拉取历史日线。
  - `/api/v1/simulator/counterfactual` 原先不在 `RateLimiter.DATA_PATHS`，可绕过数据/扫描类 6 calls/min/IP 限流。
- Impact:
  - 如果服务被错误暴露或代理鉴权/限流失效，攻击者可重复触发历史行情读取和模拟计算，造成上游数据压力与本地资源消耗。
- Fix:
  - 将 `/api/v1/simulator/counterfactual` 纳入 `RateLimiter.DATA_PATHS` / `LIMITED_PATHS`。
  - 不新增上游固定 timeout，不改变 simulator 算法、数据源选择或硬风控逻辑。
- Verification:
  - `pytest -q tests/test_console_web.py::test_counterfactual_uses_data_rate_limit tests/test_console_web.py::test_cache_refresh_uses_data_rate_limit tests/test_console_web.py::test_legacy_cache_refresh_redirect_uses_data_rate_limit tests/test_console_web.py::test_simulator_counterfactual_rejects_non_object_json_body tests/test_console_web.py::test_simulator_counterfactual_rejects_invalid_unit_shares tests/test_console_web.py::test_simulator_counterfactual_success_envelope_wraps_result` -> `6 passed, 1 warning`
  - route matrix: `missing_data_paths=[]`, `family_counterfactual=data`
  - `ruff check src/advanced_trading_agent/web/security.py tests/test_console_web.py` -> `All checks passed!`

### QD-SEC-016: 破坏性写接口缺少应用层写入频率保护

- Rule ID: FASTAPI-LIMITS-001 / FASTAPI-AUTHZ-001 defense-in-depth
- Severity: Low under intended loopback deployment; Medium if proxy controls are incomplete
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/web/security.py:111-171`
  - `src/advanced_trading_agent/web/console.py:304-310`
  - `tests/test_console_web.py:1431-1455`
- Evidence:
  - `/api/v1/memory/clear`、`DELETE /api/v1/roundtable/conversations/{conversation_id}`、`POST /api/v1/portfolio/orders` 都是状态变更/破坏性写路径。
  - 这些路径有 same-origin 防护或 raw order lockdown，但原先没有应用层 per-IP 写入频率保护。
- Impact:
  - 如果服务被错误暴露或同源页面被滥用，攻击者可高频触发清空/删除/写入类请求，造成记忆数据破坏噪声或纸面账户写入压力。
- Fix:
  - 新增 `write` 限流族，默认 30 calls/min/IP。
  - 写路径 exact match 覆盖 `/api/v1/memory/clear`、`/api/v1/portfolio/orders`；动态会话删除用 prefix 识别。
  - middleware 使用 `RateLimiter.is_limited_path(path, method)`，保证 GET conversation 详情不进入 write 限流。
- Verification:
  - `pytest -q tests/test_console_web.py::test_write_endpoints_use_write_rate_limit tests/test_console_web.py::test_dynamic_conversation_delete_is_write_limited tests/test_console_web.py::test_counterfactual_uses_data_rate_limit tests/test_console_web.py::test_v1_roundtable_run_uses_rt_rate_limit` -> `4 passed, 1 warning`
  - route matrix: `portfolio_orders_post=True`、`memory_clear_delete=True`、`conversation_delete=True`、`conversation_get=False`、`write_family=write`
  - `ruff check src/advanced_trading_agent/web/security.py src/advanced_trading_agent/web/console.py tests/test_console_web.py` -> `All checks passed!`

### QD-SEC-017: LLM provider 异常日志缺少 secret 脱敏

- Rule ID: SECRET-HANDLING-002 / FASTAPI-RESP-002 defense-in-depth
- Severity: Medium
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/core/redaction.py:1-40`
  - `src/advanced_trading_agent/llm/client.py:85-90`
  - `src/advanced_trading_agent/llm/client.py:707-709`
  - `src/advanced_trading_agent/llm/client.py:759-787`
  - `tests/test_llm_resilience.py:285-305`
- Evidence:
  - 公开 JSON/SSE 响应已使用 `safe_error_message()`，但 LLM retry / failover / provider error 日志仍直接记录异常对象。
  - provider SDK 异常可能包含请求摘要、`Authorization`、`OPENAI_API_KEY=...` 或 `sk-...` 样式字符串。
- Impact:
  - 即使前端响应不回显 secret，服务端日志、CI 日志或 debug 输出仍可能保留密钥样式字符串，扩大泄露面。
- Fix:
  - 新增 `core.redaction.safe_error_message()`，由 Web 响应和 LLM 日志共用。
  - LLM client 的 retry、failover、structured-output fallback 和 generic call failure 日志均使用脱敏后的异常文本。
- Verification:
  - `pytest -q tests/test_llm_resilience.py::TestLLMClientResilience::test_chat_error_logs_redact_secret_like_values tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets` -> `4 passed, 1 warning`
  - `ruff check src/advanced_trading_agent/core/redaction.py src/advanced_trading_agent/web/security.py src/advanced_trading_agent/llm/client.py tests/test_llm_resilience.py tests/test_console_web.py` -> `All checks passed!`

### QD-SEC-018: 前端动态 class 属性未统一收口

- Rule ID: JS-XSS-001 / DOM-ATTR-001 defense-in-depth
- Severity: Medium
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/web/static/console.js:1527-1530`
  - `src/advanced_trading_agent/web/static/console.js:2150-2158`
  - `src/advanced_trading_agent/web/static/console.js:2443-2449`
  - `src/advanced_trading_agent/web/static/console.js:3204-3208`
  - `src/advanced_trading_agent/web/static/console.js:4130-4166`
  - `src/advanced_trading_agent/web/static/console.js:4186-4194`
  - `tests/test_console_web.py:1843-1849`
- Evidence:
  - `decision`、`action`、`stance`、KPI status、risk/data health status 等后端 payload 字段进入 `innerHTML` 模板中的 `class="... is-${...}"` 属性。
  - 文本字段已用 `esc()`，但 class token 仍应单独按 allowlist 收口，不能只依赖业务端当前枚举。
- Impact:
  - 如果未来后端事件、缓存或测试夹具传入异常 class token，前端可能产生属性拼接风险、样式污染或 DOM 渲染异常。
- Fix:
  - 复用并扩展 `classToken()` allowlist，覆盖状态、立场、决策和动作类名；未知 token 统一落到 `unknown`。
  - stance、counterfactual、KPI、risk snapshot、data health 的动态 class 均改为 `classToken(...)`。
  - `setDataGateVendor()` 对 vendor id 做固定供应商白名单，避免 selector 来源漂移。
- Verification:
  - `pytest -q tests/test_console_web.py::test_roundtable_template_keeps_only_real_agent_speech_and_uses_pages tests/test_console_web.py::test_write_endpoints_use_write_rate_limit tests/test_console_web.py::test_dynamic_conversation_delete_is_write_limited tests/test_llm_resilience.py::TestLLMClientResilience::test_chat_error_logs_redact_secret_like_values` -> `4 passed, 1 warning`
  - `pytest -q tests/test_web_ui.py::test_home_page_includes_tab_nav_and_etf_eval tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets` -> `4 passed, 1 warning`
  - `ruff check tests/test_console_web.py tests/test_web_ui.py` -> `All checks passed!`

### QD-SEC-019: legacy 写入重定向未进入 write 限流族

- Rule ID: FASTAPI-LIMITS-001 / FASTAPI-REDIRECT-001 defense-in-depth
- Severity: Medium
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/web/security.py:111-122`
  - `src/advanced_trading_agent/web/security.py:136-141`
  - `src/advanced_trading_agent/web/console.py:3967-3984`
  - `tests/test_console_web.py:1451-1477`
- Evidence:
  - v1 写入路径已进入 `write` 限流族，但 legacy redirect 路径 `/api/orders` POST 和 `/api/conversations/{id}` DELETE 仍被 `_family_for()` 归为 `default`。
  - 这些 legacy 路由本身只返回 301，不直接写入；但它们仍是破坏性/写入入口的兼容路径，应和目标 v1 路径共享写入频率保护。
- Impact:
  - 如果客户端或代理继续使用 legacy 路径，应用层写入限流矩阵不完整；这会让兼容入口与 v1 入口形成不同安全语义。
- Fix:
  - 将 `/api/orders` 加入 `WRITE_PATHS`。
  - 将 `/api/conversations/` 加入 method-aware `WRITE_PREFIXES`，DELETE 进入 write 限流，GET 详情不受影响。
- Verification:
  - `pytest -q tests/test_console_web.py::test_write_endpoints_use_write_rate_limit tests/test_console_web.py::test_legacy_write_redirects_use_write_rate_limit tests/test_console_web.py::test_dynamic_conversation_delete_is_write_limited tests/test_console_web.py::test_legacy_cache_refresh_redirect_uses_data_rate_limit` -> `4 passed`
  - `ruff check src/advanced_trading_agent/web/security.py tests/test_console_web.py` -> `All checks passed!`
  - route matrix: `/api/orders POST -> write True`、`/api/orders GET -> write False`、`/api/conversations/demo DELETE -> write True`、`/api/conversations/demo GET -> write False`

### QD-SEC-020: Web console handler 异常日志缺少 secret 脱敏

- Rule ID: SECRET-HANDLING-002 / FASTAPI-LOG-001 defense-in-depth
- Severity: Medium
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/web/console.py`
  - `tests/test_console_web.py::test_cache_refresh_error_logs_redact_exception_secrets`
- Evidence:
  - `QD-SEC-017` 已修复 LLM provider 日志，但 Web console 多个 handler 仍使用 `logger.exception(...)` 或直接把 `exc` / `e` 传给 `logger.warning(...)`。
  - traceback 末尾会包含异常字符串；如果上游异常携带 `Authorization`、Bearer token 或 `sk-...` 样式值，服务端日志仍可能泄露 secret。
- Impact:
  - 即使公开 JSON/SSE 响应和 LLM client 日志已脱敏，Web API handler 日志仍可能成为密钥泄露面，尤其是 CI / systemd / container 日志被集中采集时。
- Fix:
  - Web console handler 日志统一改为 `safe_error_message(...)` 后再输出。
  - AutoGen market-hotspot fallback 的 error event 也使用同一脱敏消息。
  - 移除 Web console 中的 `logger.exception(...)`，避免 traceback 自动追加原始异常字符串。
- Verification:
  - `pytest -q tests/test_console_web.py::test_cache_refresh_error_logs_redact_exception_secrets tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets` -> `3 passed, 1 warning`
  - `ruff check src/advanced_trading_agent/web/console.py tests/test_console_web.py` -> `All checks passed!`
  - `rg -n "logger\\.exception|logger\\.(warning|error)\\([^\\n]*(,\\s*(exc|e)\\)|\\{(exc|e)\\})" src\\advanced_trading_agent\\web\\console.py` -> no matches

### QD-SEC-021: 非 Web 业务模块原始异常日志缺少统一脱敏兜底

- Rule ID: SECRET-HANDLING-002 / LOG-REDACTION-001 defense-in-depth
- Severity: Medium
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/core/redaction.py`
  - `src/advanced_trading_agent/core/_common.py`
  - `src/advanced_trading_agent/__init__.py`
  - `tests/test_redaction.py`
- Evidence:
  - 修复 `QD-SEC-020` 后，继续扫描 `src/` 仍发现大量非 Web 模块以 `logger.warning("... %s", exc)` / `logger.error("... %s", e)` 形式记录原始异常对象。
  - 这些模块覆盖 data_agent、agent、roundtable、tool_nodes、simulator 等路径；逐个替换容易漏掉新增调用点。
- Impact:
  - 上游供应商、LLM SDK 或本地 worker 异常如果包含 Authorization、Bearer token、provider API key 名称或 `sk-...` 样式值，可能通过非 Web 模块日志进入 `runtime.log` / CI 日志。
- Fix:
  - 在 `core.redaction` 新增 `redact_text()` 与幂等 `install_log_redaction()`。
  - 通过 `logging.setLogRecordFactory(...)` 在格式化前清洗 `record.msg` 与 `record.args`，覆盖字符串、异常对象、tuple/list 和 mapping 参数。
  - 在包初始化与 `setup_logging()` 中安装该全局日志脱敏器；不改变业务控制流、采集逻辑或风控判断。
- Verification:
  - `pytest -q tests/test_redaction.py tests/test_console_web.py::test_cache_refresh_error_logs_redact_exception_secrets tests/test_llm_resilience.py::TestLLMClientResilience::test_chat_error_logs_redact_secret_like_values` -> `4 passed, 1 warning`
  - `ruff check src/advanced_trading_agent/core/redaction.py src/advanced_trading_agent/core/_common.py src/advanced_trading_agent/__init__.py tests/test_redaction.py` -> `All checks passed!`

### QD-SEC-022: cache refresh 采集窗口参数缺少边界校验

- Rule ID: FASTAPI-VALID-001 / FASTAPI-LIMITS-003
- Severity: Medium
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/web/console.py`
  - `tests/test_console_web.py::test_cache_refresh_rejects_non_integer_cache_days`
  - `tests/test_console_web.py::test_cache_refresh_rejects_out_of_range_cache_days`
- Evidence:
  - `POST /api/v1/data/cache/refresh` 将 `payload.get("cache_days", 60)` 直接传入 `int(...)`；非法字符串触发 500。
  - `cache_days=0/-1/366` 会进入 cache builder，缺少昂贵采集窗口的最小/最大边界。
- Impact:
  - 错误类型会产生不必要的 500；过大窗口可能扩大上游数据采集和本机缓存构建成本。该问题不涉及 timeout，也不改变数据源选择。
- Fix:
  - 将 `cache_days` 限定为整数 `1..365`。
  - 非整数或越界值返回 400 `invalid_cache_days`，并在调用 `build_cache.build` 前短路。
- Verification:
  - `pytest -q tests/test_console_web.py::test_cache_refresh_rejects_non_integer_cache_days tests/test_console_web.py::test_cache_refresh_rejects_out_of_range_cache_days tests/test_console_web.py::test_cache_refresh_uses_data_rate_limit` -> `3 passed, 1 warning`
  - `ruff check src/advanced_trading_agent/web/console.py tests/test_console_web.py` -> `All checks passed!`

### QD-SEC-023: 圆桌问题文本缺少长度上限

- Rule ID: FASTAPI-VALID-001 / LLM-COST-001
- Severity: Medium
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/web/console.py`
  - `tests/test_console_web.py::test_roundtable_preview_rejects_oversized_question`
  - `tests/test_console_web.py::test_live_roundtable_endpoint_rejects_oversized_question`
  - `tests/test_console_web.py::test_run_roundtable_rejects_oversized_question_before_costly_work`
- Evidence:
  - `/api/v1/roundtable/run` 和 `/api/v1/roundtable/preview` 只检查 `q` 是否为空，没有字符上限。
  - body size limit 和 rate limit 已存在，但超长问题仍可进入分类、记忆、知识检索、LLM semantic fallback 或 worker 路径。
- Impact:
  - 过长输入会放大 CPU/内存/LLM token 成本，并可能拖慢前端 SSE 会话；这不是数据源 timeout 问题，也不改变策略逻辑。
- Fix:
  - 新增 `_MAX_QUESTION_CHARS = 4000`。
  - POST run、GET preview、直接 `run_roundtable(...)` 均在昂贵逻辑前短路。
  - API 错误响应返回 400 `question_too_long`。
- Verification:
  - `pytest -q tests/test_console_web.py::test_roundtable_preview_rejects_oversized_question tests/test_console_web.py::test_live_roundtable_endpoint_rejects_oversized_question tests/test_console_web.py::test_run_roundtable_rejects_oversized_question_before_costly_work` -> `3 passed, 1 warning`
  - `ruff check src/advanced_trading_agent/web/console.py tests/test_console_web.py` -> `All checks passed!`

### QD-SEC-024: raw order 解锁后非法 intent 冒成 500

- Rule ID: FASTAPI-VALID-001 / EXECUTION-INPUT-001
- Severity: Medium
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/web/console.py`
  - `tests/test_console_web.py::test_raw_order_rejects_invalid_intent_before_cache_lookup`
- Evidence:
  - `POST /api/v1/portfolio/orders` 默认由 `ATA_ALLOW_RAW_ORDERS` 锁住，但显式解锁后，负数 `shares`、同时传 `shares` + `notional`、非法 `price_field` 会让 `OrderIntent` 的 Pydantic 校验异常冒到 FastAPI 500。
  - 这些输入本来属于客户端 400；同时应在读取 LocalMarketCache 前短路，避免畸形请求继续进入数据层。
- Impact:
  - raw order 开关被运维或测试环境打开后，攻击者可用畸形 intent 制造 500 噪声，并触发不必要的后续处理路径。该修复不改变撮合规则、账户逻辑、硬风控或数据源选择。
- Fix:
  - 在 HTTP handler 内捕获 `ValidationError` / `ValueError` / `TypeError`，返回 400 `invalid_order_intent`。
  - 服务端日志继续使用 `safe_error_message(...)`，客户端只拿稳定错误码，不回显完整 Pydantic 输入明细。
- Verification:
  - `pytest -q tests/test_console_web.py::test_raw_order_rejects_invalid_intent_before_cache_lookup tests/test_console_web.py::test_write_endpoints_use_write_rate_limit` -> `2 passed, 1 warning`
  - `ruff check src/advanced_trading_agent/web/console.py tests/test_console_web.py` -> `All checks passed!`

### QD-SEC-025: Live 数据/写接口 trade_date 缺少格式校验

- Rule ID: FASTAPI-VALID-001 / FASTAPI-LIMITS-003
- Severity: Medium
- Status: Fixed
- Location:
  - `src/advanced_trading_agent/web/console.py`
  - `tests/test_console_web.py::test_data_audit_rejects_invalid_trade_date_before_scan`
  - `tests/test_console_web.py::test_cache_refresh_rejects_invalid_trade_date_before_cache_build`
  - `tests/test_console_web.py::test_raw_order_rejects_invalid_trade_date_before_cache_lookup`
- Evidence:
  - `POST /api/v1/roundtable/audit` 将任意 `trade_date` 字符串直接传给 `_scan_market_hotspots(...)`；复现中 `not-a-date` 和 5000 字符字符串都会进入扫描函数。
  - `POST /api/v1/data/cache/refresh` 对非法 `trade_date` 调用 `session_state(...)` 时会产生 500。
  - raw order 解锁后，非法 `trade_date` 也可能进入 LocalMarketCache 查询。
- Impact:
  - 攻击者可用非法或超长日期制造 500 噪声、污染 SSE 元数据，或让畸形请求继续进入数据/缓存路径。该修复只约束输入格式，不改变交易日回退、数据源选择、采集逻辑或硬风控。
- Fix:
  - 新增严格 `YYYY-MM-DD` 日期校验 helper，并用 `date.fromisoformat(...)` 拒绝不存在日期。
  - audit、cache refresh、raw order 三个 Live 数据/写入口在调用扫描、交易日解析、LocalMarketCache 前短路返回 400 `invalid_trade_date`。
- Verification:
  - `pytest -q tests/test_console_web.py::test_data_audit_rejects_invalid_trade_date_before_scan tests/test_console_web.py::test_cache_refresh_rejects_invalid_trade_date_before_cache_build tests/test_console_web.py::test_raw_order_rejects_invalid_trade_date_before_cache_lookup tests/test_console_web.py::test_cache_refresh_rejects_non_integer_cache_days tests/test_console_web.py::test_raw_order_rejects_invalid_intent_before_cache_lookup` -> `5 passed, 1 warning`
  - `ruff check src/advanced_trading_agent/web/console.py tests/test_console_web.py` -> `All checks passed!`

## 3. 接受风险 / 部署必守

### QD-SEC-002: Web console 无内置鉴权

- Rule ID: FASTAPI-AUTH-001
- Severity: High if exposed to public network; Accepted by architecture when bound to loopback + protected by reverse proxy
- Status: Accepted risk
- Location:
  - `README.md:13`
  - `docs/API.md:5`
  - `docs/LAUNCH.md:21-24`
  - `src/advanced_trading_agent/web/console.py:4048-4056`
- Evidence:
  - 文档明确 v7 删除内置 `ATA_WEB_AUTH_TOKEN`，生产必须由反向代理做 TLS + 鉴权。
  - `/api/v1/system/metrics` docstring 也说明本地优先 console 无 Web token gate。
- Impact:
  - 一旦 `8766` 直接暴露公网，任何人可访问控制台、调用数据刷新、运行圆桌、读取 metrics/记忆。
- Fix:
  - 不在本次恢复内置鉴权，避免违背 v7 架构决策。
- Mitigation:
  - 默认只绑定 `127.0.0.1`。
  - 生产反代必须启用 TLS + Basic Auth/OIDC/mTLS。
  - 反代侧限制 `/docs`、`/openapi.json`、`/api/v1/system/metrics`。
- False positive notes:
  - 在 loopback-only 本地运行不是漏洞；公网部署才变成高危。

### QD-SEC-003: API Key 自动保存到 localStorage

- Rule ID: FASTAPI-AUTH-002 / Insecure data handling
- Severity: Medium
- Status: Accepted risk by user decision
- Location:
  - `src/advanced_trading_agent/web/static/console.js:18-23`
  - `src/advanced_trading_agent/web/static/console.js:144-149`
  - `src/advanced_trading_agent/web/static/console.js:210-211`
  - `src/advanced_trading_agent/web/templates/base.html:640`
- Evidence:
  - `storageLlm.apiKey = 'ata.llmApiKey'`。
  - 请求头读取 `localStorage.getItem('ata.llmApiKey')` 并发送 `X-LLM-API-Key`。
  - API Key 输入通过 `_autoSaveLlm($('llmApiKey'), storageLlm.apiKey)` 自动保存。
- Impact:
  - 若未来出现 XSS、恶意浏览器插件或本机用户越权，localStorage 中的 LLM key 可被读取。
- Fix:
  - 用户明确要求 API Key 可以自动保存，本次不修改。
- Mitigation:
  - 继续保持当前 CSP: `script-src 'self'`，避免引入第三方脚本。
  - 不在后端日志输出 `X-LLM-API-Key`。
  - 可选: 提供 UI 开关 `remember API key`，默认按用户偏好启用。
- False positive notes:
  - 单租户、本机优先使用场景下降低风险；公用机器或浏览器扩展环境风险上升。

### QD-SEC-004: OpenAPI / Swagger / ReDoc 默认公开

- Rule ID: FASTAPI-OPENAPI-001
- Severity: Medium
- Status: Accepted risk / recommend production proxy restriction
- Location:
  - `src/advanced_trading_agent/web/console.py:79-85`
- Evidence:
  - `docs_url="/docs"`、`redoc_url="/redoc"`、`openapi_url="/openapi.json"`。
- Impact:
  - API 结构、可调用路径和 schema 公开，放大未授权访问风险。
- Fix:
  - 不在本次禁用，避免影响本地开发和文档体验。
- Mitigation:
  - 生产反代限制这些路径。
  - 后续可用 `ATA_ENABLE_DOCS=false` 在生产关闭 docs/openapi。
- False positive notes:
  - 项目当前面向本地/内网研究工具；公网部署才提高风险。

### QD-SEC-005: Prometheus metrics 无鉴权

- Rule ID: FASTAPI-RESP-001 / FASTAPI-AUTHZ-001
- Severity: Low to Medium
- Status: Accepted risk / proxy control required
- Location:
  - `src/advanced_trading_agent/web/console.py:4048-4056`
- Evidence:
  - `/api/v1/system/metrics` 直接返回 Prometheus exposition。
- Impact:
  - 暴露请求量、错误率、LLM token 使用等运营信息。
- Fix:
  - 不恢复应用层 token。
- Mitigation:
  - 生产反代仅允许监控系统访问。

## 4. 正向安全控制

### QD-OK-001: Same-origin unsafe request protection

- Location: `src/advanced_trading_agent/web/console.py:240-251`
- Evidence:
  - `POST/PUT/PATCH/DELETE` 若 `Origin` 与 `Host` 不同则返回 403。
  - DAST 验证 cross-origin POST `/api/v1/roundtable/run` 被拒绝。
- Regression:
  - `tests/test_console_web.py::test_csrf_allows_same_origin_with_port_and_rejects_cross_origin`
- Notes:
  - 项目不使用 cookie auth，传统 CSRF 风险较低；该保护仍可挡浏览器跨站误触发。

### QD-OK-002: 安全响应头

- Location: `src/advanced_trading_agent/web/console.py:176-189`
- Evidence:
  - `X-Content-Type-Options: nosniff`
  - `X-Frame-Options: DENY`
  - `Referrer-Policy: same-origin`
  - CSP: `default-src 'self'`、`script-src 'self'`、`frame-ancestors 'none'`
- Regression:
  - `tests/test_console_web.py::test_console_security_defaults_and_removed_destructive_routes`
  - `tests/test_web_ui.py::test_home_page_includes_tab_nav_and_etf_eval`
- Notes:
  - `style-src 'unsafe-inline'` 仍存在，主要是样式便利性风险，不允许 inline script。
  - 已删除模板中的 Google Fonts 外链，避免为了字体放宽 CSP 到第三方域。

### QD-OK-003: X-Forwarded-For 不默认可信

- Location: `src/advanced_trading_agent/web/security.py:130-165`
- Evidence:
  - 默认不读 XFF。
  - 只有 peer 在 `ATA_TRUSTED_PROXIES` 白名单/CIDR 内才读取 XFF 第一跳。
- Regression:
  - `tests/test_console_web.py::test_client_ip_from_headers_ignores_untrusted_x_forwarded_for`
  - `tests/test_console_web.py::test_client_ip_from_headers_honors_xff_only_for_trusted_proxy`
- Notes:
  - 这防止攻击者伪造 `X-Forwarded-For` 绕过限流。

### QD-OK-004: 高危注入模式未发现

- SAST result:
  - 无 `eval(` / `exec(`。
  - 无 `shell=True` / `os.system`。
  - 无 SQL `.execute(...)` 拼接查询。
  - 无 `yaml.load` / pickle 反序列化。
  - 无用户可控 `FileResponse`。

### QD-OK-005: Secret scanning 已在 CI

- Location: `.github/workflows/ci.yml`
- Evidence:
  - `secret-scan` job 使用 `gitleaks/gitleaks-action@v2`。
- Local scan:
  - 命中项均为测试或 mockup 中的假 key。

## 5. 不改项

### 慢数据源 timeout

- Observation:
  - `src/advanced_trading_agent/data_agent/collector.py:788` 的 Eastmoney news patch 使用 `_requests.get(...)`，当前无 timeout。
- User decision:
  - 用户明确要求不要加 timeout，因为数据源慢，硬 timeout 会导致拿不到数据。
- Recommendation:
  - 不加固定 timeout。
  - 后续可考虑“用户可配置软超时 + 进度提示 + 手动取消”，默认关闭或设很长，避免破坏数据可得性。

## 6. 建议后续

1. CI 增加 `pip-audit` 或等价依赖漏洞扫描，输出 advisory 但先不阻塞所有 PR。
2. CI 增加 Bandit 或 Semgrep 的 Python/FastAPI 规则，先 report-only，降噪后再设 gate。
3. 如果接入 Anthropic Claude Code Action，不要使用 `pull_request_target` checkout 未可信 PR head；最小化 permissions；API key 只放 GitHub Secrets。
4. 生产反代增加路径级规则:
   - `/api/v1/roundtable/*`: 更严格 rate limit + auth
   - `/api/v1/system/metrics`: 仅监控来源 IP
   - `/docs`、`/redoc`、`/openapi.json`: 内网或关闭
5. 保留 API Key 自动保存时，UI 可加“清除本机保存 key”明显入口和使用提示。
6. 继续扩展异常脱敏覆盖面到新增公开 API；provider SDK 异常不应直接假设永远不含请求摘要或 secret。

## 7. 验证清单

- `ruff check .`
- `ruff check src/advanced_trading_agent/web/console.py src/advanced_trading_agent/web/security.py tests/test_console_web.py`
- `pytest -q tests/test_console_web.py::test_v1_roundtable_run_uses_rt_rate_limit tests/test_console_web.py::test_trusted_host_rejects_unknown_host tests/test_console_web.py::test_body_size_limit_rejects_oversized_content_length tests/test_p0_features.py::test_qw_1_api_key_local_storage_keys tests/test_p0_features.py::test_qw_1_api_key_visibility_toggle_in_template`
- `pytest -q tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets tests/test_console_web.py::test_v1_roundtable_run_uses_rt_rate_limit tests/test_console_web.py::test_trusted_host_rejects_unknown_host tests/test_console_web.py::test_body_size_limit_rejects_oversized_content_length tests/test_p0_features.py::test_qw_1_api_key_local_storage_keys tests/test_p0_features.py::test_qw_1_api_key_visibility_toggle_in_template`
- `pytest -q tests/test_web_ui.py::test_home_page_includes_tab_nav_and_etf_eval tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets tests/test_console_web.py::test_v1_roundtable_run_uses_rt_rate_limit tests/test_console_web.py::test_cache_refresh_uses_data_rate_limit tests/test_console_web.py::test_trusted_host_rejects_unknown_host tests/test_console_web.py::test_body_size_limit_rejects_oversized_content_length tests/test_p0_features.py::test_qw_1_api_key_local_storage_keys tests/test_p0_features.py::test_qw_1_api_key_visibility_toggle_in_template`
- `pytest -q tests/test_console_web.py::test_v1_roundtable_run_uses_rt_rate_limit tests/test_console_web.py::test_cache_refresh_uses_data_rate_limit tests/test_console_web.py::test_legacy_cache_refresh_redirect_uses_data_rate_limit tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets tests/test_console_web.py::test_trusted_host_rejects_unknown_host tests/test_console_web.py::test_body_size_limit_rejects_oversized_content_length tests/test_web_ui.py::test_home_page_includes_tab_nav_and_etf_eval tests/test_p0_features.py::test_qw_1_api_key_local_storage_keys tests/test_p0_features.py::test_qw_1_api_key_visibility_toggle_in_template` -> `11 passed, 1 warning`
- `pytest -q tests/test_console_web.py::test_client_ip_from_headers_ignores_untrusted_x_forwarded_for tests/test_console_web.py::test_client_ip_from_headers_honors_xff_only_for_trusted_proxy`
- `pytest -q tests/test_console_web.py::test_client_ip_from_headers_ignores_untrusted_x_forwarded_for tests/test_console_web.py::test_client_ip_from_headers_honors_xff_only_for_trusted_proxy tests/test_console_web.py::test_csrf_allows_same_origin_with_port_and_rejects_cross_origin tests/test_console_web.py::test_console_security_defaults_and_removed_destructive_routes tests/test_web_ui.py::test_home_page_includes_tab_nav_and_etf_eval tests/test_console_web.py::test_v1_roundtable_run_uses_rt_rate_limit tests/test_console_web.py::test_cache_refresh_uses_data_rate_limit tests/test_console_web.py::test_legacy_cache_refresh_redirect_uses_data_rate_limit tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets tests/test_console_web.py::test_trusted_host_rejects_unknown_host tests/test_console_web.py::test_body_size_limit_rejects_oversized_content_length tests/test_p0_features.py::test_qw_1_api_key_local_storage_keys tests/test_p0_features.py::test_qw_1_api_key_visibility_toggle_in_template` -> `15 passed, 1 warning`
- `pytest -q tests/test_preflight_check.py tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets` -> `12 passed, 1 warning`
- `rg -n "<old-deepseek-fingerprint-redacted>|<old-anthropic-test-fingerprint-redacted>" . --glob '!**/__pycache__/**' --glob '!scripts/_scratch/**'` -> no matches
- `python -m pip check` -> no broken requirements
- `tomllib` 解析 `pyproject.toml` -> `starlette_declared=True`
- `Select-String requirements.lock '^starlette'` -> `starlette==0.52.1`
- `ruff check tests/test_preflight_check.py tests/test_console_web.py src/advanced_trading_agent/web/security.py` -> `All checks passed!`
- `pytest -q tests/test_console_web.py::test_simulator_counterfactual_error_envelope_carries_detail tests/test_console_web.py::test_simulator_counterfactual_rejects_non_object_json_body tests/test_console_web.py::test_simulator_counterfactual_rejects_invalid_unit_shares tests/test_console_web.py::test_simulator_counterfactual_success_envelope_wraps_result` -> `4 passed, 1 warning`
- `pytest -q tests/test_console_web.py::test_counterfactual_uses_data_rate_limit tests/test_console_web.py::test_cache_refresh_uses_data_rate_limit tests/test_console_web.py::test_legacy_cache_refresh_redirect_uses_data_rate_limit tests/test_console_web.py::test_simulator_counterfactual_rejects_non_object_json_body tests/test_console_web.py::test_simulator_counterfactual_rejects_invalid_unit_shares tests/test_console_web.py::test_simulator_counterfactual_success_envelope_wraps_result` -> `6 passed, 1 warning`
- route matrix: `missing_data_paths=[]`, `family_counterfactual=data`
- `pytest -q tests/test_console_web.py::test_write_endpoints_use_write_rate_limit tests/test_console_web.py::test_dynamic_conversation_delete_is_write_limited tests/test_console_web.py::test_counterfactual_uses_data_rate_limit tests/test_console_web.py::test_v1_roundtable_run_uses_rt_rate_limit` -> `4 passed, 1 warning`
- route matrix: `portfolio_orders_post=True`、`memory_clear_delete=True`、`conversation_delete=True`、`conversation_get=False`、`write_family=write`
- `pytest -q tests/test_llm_resilience.py::TestLLMClientResilience::test_chat_error_logs_redact_secret_like_values tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets` -> `4 passed, 1 warning`
- `ruff check src/advanced_trading_agent/web/console.py tests/test_console_web.py` -> `All checks passed!`
- `pytest -q tests/test_console_web.py::test_roundtable_template_keeps_only_real_agent_speech_and_uses_pages tests/test_console_web.py::test_write_endpoints_use_write_rate_limit tests/test_console_web.py::test_dynamic_conversation_delete_is_write_limited tests/test_llm_resilience.py::TestLLMClientResilience::test_chat_error_logs_redact_secret_like_values` -> `4 passed, 1 warning`
- `pytest -q tests/test_web_ui.py::test_home_page_includes_tab_nav_and_etf_eval tests/test_console_web.py::test_safe_error_message_redacts_common_secret_values tests/test_console_web.py::test_roundtable_stream_error_redacts_exception_secrets tests/test_console_web.py::test_cache_refresh_error_redacts_exception_secrets` -> `4 passed, 1 warning`
- `ruff check tests/test_console_web.py tests/test_web_ui.py` -> `All checks passed!`
- `pytest -q tests/test_console_web.py::test_write_endpoints_use_write_rate_limit tests/test_console_web.py::test_legacy_write_redirects_use_write_rate_limit tests/test_console_web.py::test_dynamic_conversation_delete_is_write_limited tests/test_console_web.py::test_legacy_cache_refresh_redirect_uses_data_rate_limit` -> `4 passed`
- `ruff check src/advanced_trading_agent/web/security.py tests/test_console_web.py` -> `All checks passed!`
- TestClient DAST: `rate_limit_statuses=[200,200,200,200,200,200,429]`
- TestClient DAST: `data_rate_limit_statuses=[200,200,200,200,200,200,429]`
- TestClient DAST: `legacy_cache_refresh_statuses=[301,301,301,301,301,301,429]`
- TestClient DAST: `Host: evil.example.com` 返回 400
- TestClient DAST: `Content-Length=1_048_577` 返回 413
- TestClient DAST: body 携带合成 `sk-` 风格测试密钥返回 400 且响应不包含该 secret
- `pytest tests/test_p0_features.py::test_qw_1_api_key_local_storage_keys tests/test_p0_features.py::test_qw_1_api_key_visibility_toggle_in_template -q`
- 轻量 DAST:
  - cross-origin unsafe POST -> 403
  - v1 roundtable 第 7 次请求 -> 429

