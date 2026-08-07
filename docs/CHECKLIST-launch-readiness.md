# 上线前整改 · 落地 Checklist

> 配套：[launch-readiness-2026-07-31.md](./research/launch-readiness-2026-07-31.md) · [AGENTS.md](../AGENTS.md) · [LAUNCH.md](../docs/LAUNCH.md)
> 用法：每完成一项打钩，PR 描述里 link 到本文件
> **2026-08-08 同步**：大部分 Phase 1-4 已落地（见各勾），剩余真缺口集中在
> "发布流程 / 外部工程文件 / 前端体验细节 / 正式上线灰度"。

## Phase 1 · 基础工程化

### Harness
- [x] `AGENTS.md`（v1.4）
- [x] `docs/LAUNCH.md`
- [x] `docs/RUNBOOK.md`
- [x] `docs/API.md`
- [x] `CHANGELOG.md`
- [x] `harness/contracts/`（agent_spec.template.py / prompt_checklist.md / api_design_checklist.md）
- [x] `harness/workflows/`（new_agent / new_endpoint / new_prompt / new_adr / new_release / handoff）

### CLI 清理（2026-07-31 完成）
- [x] `cli/` 目录 + `interactive_cli.py` + `test_main_cli.py` 物理删除
- [x] `main.py` 薄壳 re-export；`pyproject.toml` 删 `trading-agent` script
- [x] README / AGENTS / LAUNCH 文档 web-only
- [x] 主报告 § 12 加决策记录

### 可观测
- [x] `/healthz` + `/readyz` + `/api/v1/system/metrics`
- [x] `request_id` 中间件（X-Request-Id）
- [x] 结构化日志（JSON，`core/_common.py`）

### 部署
- [x] `Dockerfile`（多阶段 + 非 root）+ `docker-compose.yml` + `.dockerignore`
- [x] `.env.example` 完善（分组 + 注释）
- [x] `requirements.lock`（Docker 锁版本）

### 工程闸口
- [x] `.pre-commit-config.yaml`（ruff + format + yaml/toml + detect-private-key + 行尾）
- [x] `.github/PULL_REQUEST_TEMPLATE.md`
- [x] `.github/ISSUE_TEMPLATE/bug.md` + `feature.md`
- [x] CI：`ci.yml`（ruff + pytest + build wheel + gitleaks secret-scan）
- [ ] **外部工程文件**：`LICENSE`（2026-08-08 补 MIT）+ `CONTRIBUTING.md`（补）→ 已补
- [ ] `README.md` 加"最新版本" + "状态"徽章 → 2026-08-08 已补

## Phase 2 · Agent prompt 升级

### Spec 改造（2026-07-31 完成）
- [x] `AgentSkillSpec` v2 6 段（version / role_contract / input_contract / output_contract / boundary_rules / failure_modes / reject_phrases / few_shot_examples）
- [x] 11 个 Agent spec 全部 v2（system / market / event / analysis / memory / report / approval / hot_money / policy / unlock / risk + data_prep 2026-08-06）
- [x] `tests/test_specs_v2.py`：断言所有 Agent 6 段齐全
- [x] `tests/test_roundtable_rules.py`：圆桌越界发言被拒
- [x] prompt 检查表 16 项（`harness/contracts/prompt_checklist.md`）
- [x] `tests/test_prompt_regression.py`：历史决策 A/B 骨架（2026-08-08 落地——离线断言
  样本不触发 reject_phrases，样本 <20 自动 skip，数据积累后自动启用；在线 A/B 标
  @network 待数据+key 就绪手动跑）

## Phase 3 · API/UI 改造

### API（2026-07-31 完成）
- [x] OpenAPI（`docs_url="/api/docs"`）
- [x] `/api/v1/` 路由 + 旧路径 301 redirect
- [x] 统一响应格式 `{ok, data, meta}` + 12 种错误码
- [x] 幂等键（`web/idempotency.py`）
- [x] 中间件链（request_id → security → auth → rate-limit → format → metrics）
- [x] `docs/API.md` 与端点同步（`scripts/audit_frontend_backend_contract.py` + 契约测试纳入 CI）

### UI（2026-08-06 chat-first 重构；原 5-tab 计划被单视图取代，legacy 保留在 git 历史）
- [x] chat-first 单视图 + 右抽屉（LLM Key / 数据采集）
- [x] SSE 流式事件（conversation_started / agent_evidence / verdict / final_reply / error）
- [x] 前端契约审计脚本 + 契约测试（missing == 0 为 CI 门）
- [x] **ErrorBoundary（LLM 断流不白屏, 2026-08-08）**：全局错误横幅 + window.onerror/unhandledrejection
  + 后端上报 + SSE 重试卡片；v6.10 补 connectSSE onStatus → 顶栏状态点实时显示
  连接/重连中/断开
- [x] **移动端响应式（768 / 480, 2026-08-08 v6.10）**：≤768px 侧边栏→左侧覆盖层+历史按钮+遮罩；
  ≤480px 抽屉 100vw（修 375px 屏溢出）+ 聊天/输入区收紧 + 顶栏降噪
- [x] **快捷键（2026-08-08 v6.10）**：`/` 聚焦输入 · `n` 新建对话 · `r` 重发上一条 · `Esc` 关抽屉
  （static/shortcuts.js, 依赖注入可测）

## Phase 4 · 可观测 + 烟测

### 观测
- [x] prometheus 指标（`web/metrics.py`）
- [x] LLM 客户端重试（指数退避 + jitter）+ 熔断器（CircuitBreaker）
- [ ] Grafana 面板模板（可选，低优先）

### 烟测
- [x] `scripts/smoke.sh` / `smoke.ps1`：健康端点 + 端到端 1 个圆桌流
- [x] `.github/workflows/smoke.yml`：每个交易日自动跑
- [x] `.github/workflows/daily-cache.yml`：每日数据缓存

### 决策
- [x] ADR 模板 + 21 份 ADR（含 0018 GraphFlow 双轮 / 0019 fail-fast / 0020 硬风控接线 / 0021 东财主源）

## Phase 5 · 上线（每完成上面一项，灰度比例可上调）

- [ ] **发布流程**：`harness/workflows/new_release.md`（2026-08-08 补）——首次真实发版时走一遍
- [ ] Phase 1-2 完成 → 内测
- [ ] Phase 3 完成 → 小流量 5%
- [ ] Phase 4 完成 → 半量 50%
- [ ] 连续 7 天稳定 → 全量

---

## 进度

- **2026-07-31** v1.0 报告 + AGENTS.md + LAUNCH.md + 思维导图已落地；API v1 + 可观测 + 部署 + 烟测完成
- **2026-08-06** chat-first UI 重构；DataPrep ReAct Agent + 确认 Gate（ADR-0019）
- **2026-08-08** 接口缺陷修复两轮 15 项；死代码清理完成；ADR-0020/0021；harness 补 3 个工作流；LICENSE / CONTRIBUTING / README 徽章补齐
- **剩余缺口**：test_prompt_regression 在线 A/B（等样本 ≥20 + LLM key）、Grafana 面板（可选）、
  首次真实发版走 new_release 流程、Phase 5 灰度
