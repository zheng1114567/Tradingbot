# 贡献指南（CONTRIBUTING）

欢迎贡献！这是一个**研究辅助**项目（A 股板块 ETF 观察池分析，不接实盘、不构成交易建议）。
任何改动前，请先读完入口规约：

## 必读

| 顺序 | 文件 | 用途 |
|------|------|------|
| 0 | `harness/AGENT_CONTEXT.md` | AI Agent / 新人 5 分钟快照（架构 + 不变量 + 已知坑） |
| 1 | `AGENTS.md` | **入口规约**（硬风控不可覆盖 / spec / 圆桌 / 工具白名单 / 必做测试） |
| 2 | `docs/LAUNCH.md` | 上线手册 |
| 3 | `docs/API.md` | API 文档（加端点前必看） |

## 提 PR 的流程

1. **找对应工作流**：`harness/workflows/` 按场景（new_agent / new_endpoint /
   new_prompt / new_adr / new_release / handoff），每步都是 checkbox。
2. **遵守规约**（详见 AGENTS.md § 3-§ 5）：
   - 改 `risk/hard_risk.py` 必须写 ADR（`docs/ADR/NNN-xxx.md`，模板 0000）
   - 每个 Agent 必须在 `agents/specs.py` 注册 6 段 spec；改 prompt 必须 bump version
   - 新 API：Pydantic 入参 + 鉴权 + 限流 + 更新 `docs/API.md` + CHANGELOG
   - 用户可见变化：更新 `CHANGELOG.md`；改部署：更新 `docs/LAUNCH.md`
3. **提交**：Conventional Commits（`feat:` / `fix:` / `refactor:` / `docs:` / `test:` / `chore:`），
   一个 commit 一个目的。**不要 push / force-push / merge 到 main。**
4. **自测**（Windows 先激活 venv：`$env:Path = ".\.venv\Scripts;$env:Path"`）：
   ```
   ruff check .
   ruff format --check .
   pytest -m "not live and not network and not e2e and not slow" --tb=short
   ```
   e2e 烟测：`powershell -NoProfile -ExecutionPolicy Bypass -File scripts\smoke.ps1`（或 `bash scripts/smoke.sh`）。
5. **PR 描述**按 `.github/PULL_REQUEST_TEMPLATE.md` 4 段：为什么 / 改了什么 / 怎么测 / 风险。

## 项目状态

最新版本 / 变更历史：`CHANGELOG.md`；上线前缺口：`docs/CHECKLIST-launch-readiness.md`；
线上事故：`docs/RUNBOOK.md`。

## 许可

[MIT](LICENSE)。研究辅助性质，输出不构成任何投资建议（P0-1 disclaimer 不可绕过）。
