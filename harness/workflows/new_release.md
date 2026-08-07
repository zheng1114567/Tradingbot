# 发布新版本 · 6 步流程

> 适用：切一个可对外使用的版本（语义化版本号 bump + CHANGELOG 归档 + 容器镜像）。
> 对应规约：[AGENTS.md § 6.1 Commit](../../AGENTS.md)（Conventional Commits）、
> [docs/LAUNCH.md](../../docs/LAUNCH.md)（上线手册，含灰度策略）。
> 版本号：[Semantic Versioning](https://semver.org/lang/zh-CN/) —— 破坏性 +1.0、向后兼容 +0.1、bugfix +0.0.1。
> **必读**：[`harness/AGENT_CONTEXT.md`](../AGENT_CONTEXT.md)（5 分钟项目快照）

- [ ] **1. 预检**：`git status` 干净（或仅本次发布文件）；`pytest -m "not live and not network and not e2e and not slow" --tb=short -q`
  全绿；`ruff check .` + `ruff format --check .` 干净；`bash scripts/smoke.sh`（或 .ps1）通过。
- [ ] **2. 归档 CHANGELOG**：把 `[Unreleased]` 内容归入新版本小节 `[x.y.z] - YYYY-MM-DD`，
  按 Added / Changed / Fixed / Docs 分组；不完整的条目留在 Unreleased。
- [ ] **3. bump 版本**：`pyproject.toml` 的 `version` + 需要时更新 README 徽章 / 文档里的版本引用；
  同一 commit 内完成（`chore(release): vX.Y.Z`）。
- [ ] **4. 打 tag + 构建**：`git tag vX.Y.Z`（annotated）；CI 会跑 wheel 构建 + secret-scan；
  本地如需验证镜像：`docker build -t qd-roundtable:X.Y.Z . && docker compose up`。
- [ ] **5. 上线走 LAUNCH**：按 `docs/LAUNCH.md § 3 灰度策略` 分阶段放量；
  v7 起生产必须走反向代理（nginx / Caddy / cloud LB）做 TLS + 鉴权，8766 不裸奔公网。
- [ ] **6. 发布后 48h**：盯 `docs/LAUNCH.md § 5 监控指标`（/healthz /readyz /api/v1/system/metrics）；
  出问题按 `docs/RUNBOOK.md` 走应急流程，必要时 `docs/LAUNCH.md § 4 回滚`。

> 注意：仓库规约（AGENTS.md § 12.5）禁止 sub-agent 直接 push/merge —— 打 tag 与推送
> 只能由人类操作者执行，子 agent 只能准备到"commit 就绪"状态。
