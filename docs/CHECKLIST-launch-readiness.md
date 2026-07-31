# 上线前整改 · 落地 Checklist

> 配套：[launch-readiness-2026-07-31.md](./launch-readiness-2026-07-31.md) · [AGENTS.md](../AGENTS.md) · [LAUNCH.md](../docs/LAUNCH.md)
> 用法：每完成一项打钩，PR 描述里 link 到本文件

## Phase 1 · 第 1 周 · 基础工程化

### Harness
- [x] `AGENTS.md`（已写）
- [x] `docs/LAUNCH.md`（已写）
- [ ] `docs/RUNBOOK.md`
- [ ] `docs/API.md`
- [x] `CHANGELOG.md`
- [x] `harness/contracts/agent_spec.template.py`
- [x] `harness/contracts/prompt_checklist.md`
- [x] `harness/contracts/api_design_checklist.md`
- [x] `harness/workflows/new_agent.md`
- [x] `harness/workflows/new_endpoint.md`
- [x] `harness/workflows/new_prompt.md`

### CLI 清理
- [x] `cli/` 目录物理删除
- [x] `interactive_cli.py` 物理删除
- [x] `tests/test_main_cli.py` 物理删除
- [x] `main.py` 改成薄壳 re-export（业务函数搬到 `core/cli_helpers.py`）
- [x] `pyproject.toml` 删 `trading-agent` script
- [x] README / AGENTS / LAUNCH 文档已 web-only
- [x] 主报告 § 12 加决策记录

### 可观测
- [ ] `/healthz` 端点
- [ ] `/readyz` 端点（检查 memory/cache/llm）
- [ ] `/api/v1/system/metrics`（prometheus 格式）
- [ ] `request_id` 中间件
- [ ] 结构化日志格式（JSON）

### 部署
- [ ] `Dockerfile`（多阶段）
- [ ] `docker-compose.yml`
- [ ] `.dockerignore`
- [ ] `.env.example` 完善（分组 + 注释）

### 工程闸口
- [ ] `.pre-commit-config.yaml`（ruff + ruff-format + check-yaml + check-toml + detect-private-key）
- [ ] `.github/PULL_REQUEST_TEMPLATE.md`
- [ ] `.github/ISSUE_TEMPLATE/bug.md`
- [ ] `.github/ISSUE_TEMPLATE/feature.md`

### 入口收敛
- [x] **CLI/REPL 已删（2026-07-31）** —— 物理删除 `src/advanced_trading_agent/cli/` 整目录与 `interactive_cli.py`，只留 web console —— 见 `launch-readiness-2026-07-31.md` § 12
- [x] **`trading-agent` console script 已删** —— `pyproject.toml` 不再注册该入口，仅保留 `console` 指向 `web.console:main`
- [x] **`main.py` 已瘦身为 re-export 薄壳**（< 100 行）—— 业务函数已迁至 `core/cli_helpers.py`，原 `cli/_common.py` 迁至 `core/_common.py`
- [x] **`test_main_cli.py` 已删** —— 改测 `core/cli_helpers._infer_sector_from_question`（后续如需保留可重建）
- [x] **文档同步** —— `README.md` / `AGENTS.md` / `LAUNCH.md` / `CHECKLIST-launch-readiness.md` 全部切到 web-only

### 文档
- [ ] `README.md` 加 "最新版本" + "状态" 徽章
- [ ] ADR 模板 `docs/ADR/0000-template.md`

## Phase 2 · 第 2 周 · Agent prompt 升级

### Spec 改造
- [ ] 改 `AgentSkillSpec` dataclass（加 version / role_contract / input_contract / output_contract / boundary_rules / failure_modes / reject_phrases / few_shot_examples）
- [ ] `agents/prompts/v2/` 目录结构
- [ ] 迁移 12 个 Agent spec：
  - [ ] system
  - [ ] market
  - [ ] event
  - [ ] analysis
  - [ ] backtest
  - [ ] memory
  - [ ] report
  - [ ] approval
  - [ ] hot_money
  - [ ] policy
  - [ ] unlock
  - [ ] risk

### 圆桌规则
- [ ] 扩展 `ROUNDTABLE_RULES` 加 5 条
- [ ] `roundtable/base_autogen_roundtable.py` 注入通用规则
- [ ] 加 token 预算硬限制

### 测试
- [ ] `tests/test_specs_v2.py`：断言所有 12 Agent 6 段齐全
- [ ] `tests/test_prompt_regression.py`：用 100 条历史决策做 A/B
- [ ] `tests/test_roundtable_rules.py`：圆桌越界发言被拒

### 文档
- [ ] `agents/prompts/v2/README.md` 写迁移指南
- [ ] 更新 [AGENTS.md](../AGENTS.md) § 3.3

## Phase 3 · 第 3 周 · API/UI 改造

### API
- [ ] 启 OpenAPI（`docs_url="/api/docs"`，生产可关）
- [ ] 加 `/api/v1/` 路由（保留旧路径 6 个月，301 redirect）
- [ ] 统一响应格式中间件（`{ok, data, meta}` / `{ok, error, meta}`）
- [ ] 错误码体系（`ErrorCode` 枚举）
- [ ] 幂等键（POST 加 `Idempotency-Key` header）
- [ ] 通用中间件链（request_id → security → auth → rate-limit → format → metrics）
- [ ] `docs/API.md` 与新端点同步

### UI
- [ ] 拆 5 tab + URL 路由（History API）
- [ ] Loading 骨架屏
- [ ] ErrorBoundary（LLM 断流不白屏）
- [ ] 移动端响应式（768 / 480 断点）
- [ ] 快捷键（`r` / `n` / `/`）
- [ ] 设计 token 扩展（font / space / radius / animation）

## Phase 4 · 第 4 周 · 可观测 + 烟测

### 观测
- [ ] prometheus 指标收集（qps / latency / llm_cost / rate_limit / risk_veto / cache_hit）
- [ ] LLM 客户端加重试（指数退避 + jitter）
- [ ] LLM 客户端加熔断器
- [ ] Grafana 面板模板（可选）

### 烟测
- [ ] `scripts/smoke.sh`：CLI `--date` 跑通
- [ ] `scripts/smoke.sh`：web console 健康端点
- [ ] `scripts/smoke.sh`：端到端 1 个圆桌流
- [ ] `.github/workflows/smoke.yml`：每日跑

### 决策
- [ ] `docs/ADR/0000-template.md`
- [ ] `docs/ADR/0001-agent-spec-v2.md`
- [ ] `docs/ADR/0002-api-versioning.md`
- [ ] `docs/ADR/0003-ui-multitab.md`

## Phase 5 · 上线（每完成上面一项，灰度比例可上调）

- [ ] Phase 1-2 完成 → 内测
- [ ] Phase 3 完成 → 小流量 5%
- [ ] Phase 4 完成 → 半量 50%
- [ ] 连续 7 天稳定 → 全量

---

## 进度

- **2026-07-31** v1.0 报告 + AGENTS.md + LAUNCH.md + 思维导图已落地
- **TBD** Phase 1 其余文件
- **TBD** Phase 2-4
