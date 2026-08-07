# Harness · 脚手架说明

`harness/` 给 AI Agent 和人类开发者共用——`contracts/` 放可复用的检查表和模板，`workflows/` 放按场景拆分的流程。所有内容与 [AGENTS.md](../AGENTS.md) § 3 规约、§ 5 必写项一一对应；改完代码若发现本目录没覆盖的新场景，请补 `.md` 而不要把规则塞回 `AGENTS.md`。模板文件（`*.py`）必须 `python -c "import ast; ast.parse(...)"` 通过；流程文件（`*.md`）步骤用 `- [ ]` checkbox。

## 0. AI Agent / 新人 5 分钟快照

**👉 先读 [AGENT_CONTEXT.md](AGENT_CONTEXT.md)** —— 接手本项目必看：
- 项目一句话 + 架构速记
- 必读文件位置（按"想改什么"分组）
- 关键命令（build / test / lint / dev）
- 当前状态（最近 3 次重要改动）
- 不变量 / 已知坑（**改前必读**）
- 给子 agent 派任务的标准结构

子 agent 任务 prompt 的"必读"段统一引用本文，不重复列项目背景。

## 1. 子 agent 团队（钱盾 coding team）

5 角色 + 共享价值观，prompt 在全局 `~/.pi/agent/agents/`（不在本仓库）：

| 角色 | 触发词 | 产出 schema |
|------|--------|-------------|
| `scout` | 定位 / 找 / 查 / 扫一遍 / 在哪 | Files Retrieved / Key Code / Gotchas |
| `architect` | 设计 / 方案 / 拆解 / 架构 | Plan / Verification Plan / ADR? |
| `implementer` | 写 / 改 / 实现 / 修 / 落地 | Commits / Verification Run |
| `verifier` | 验证 / 复现 / 挂了 / 没通过 | Verdict PASS/FAIL + Root Cause |
| `reviewer` | 审 / 检查 / PR review | Findings / Verdict APPROVE/CHANGES/BLOCK |

委派与交接约定见 [workflows/handoff.md](workflows/handoff.md)；
完整规约见 [AGENTS.md § 12](../AGENTS.md)。

## 2. contracts/（可复用检查表）

| 文件 | 用途 |
|------|------|
| `agent_spec.template.py` | 新 Agent 的 6 段 spec 模板 |
| `prompt_checklist.md` | 改 prompt 前 16 项自检 |
| `api_design_checklist.md` | 新端点前 15 项自检 |

## 3. workflows/（按场景流程）

| 文件 | 场景 |
|------|------|
| `new_agent.md` | 加新领域 Agent（7 步） |
| `new_endpoint.md` | 加新 FastAPI 端点（5 步） |
| `new_prompt.md` | 改 / 派生 Agent prompt（3 步） |
| `new_adr.md` | 写架构决策记录（6 步） |
| `new_release.md` | 发布新版本（6 步） |
| `handoff.md` | 子 agent 委派与交接（5 节） |

## 4. 配套文档（docs/）

| 文档 | 用途 |
|------|------|
| `docs/ADR/NNN-*.md` | 架构决策记录（21 份 + 模板） |
| `docs/API.md` | 全端点契约（同步靠 audit 脚本） |
| `docs/LAUNCH.md` | 上线手册（灰度 / 回滚 / 监控） |
| `docs/RUNBOOK.md` | 线上事故应急 |
| `docs/research/*.md` | 审计 / 整改报告 |
