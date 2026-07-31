# Pull Request

> 仓库规约：[AGENTS.md § 6.2 PR](../../AGENTS.md)。标题用 `<type>(<scope>): <subject>`（例：`feat(agent): add sentiment aggregator`）。
> 关联 Issue：用 `Closes #123` / `Refs #456` 语法。
> 改动来自 Mavis 时，commit 加 `Co-Authored-By: Mavis <noreply@minimax.io>`。

---

## 为什么

<!--
说明这次改动的动机：解决了什么问题 / 填补了什么缺口 / 对应哪条规约 / 引用哪个 Issue。
如果只是顺手重构，也请明说，不要让评审猜。
-->

## 改了什么

<!--
列出主要变更点，按文件 / 模块 / 风险级别组织。新增文件、删除文件、改动接口都必须列。
涉及硬风控 / 状态 schema / API 入参 → 单独标 ⚠️。
-->

## 怎么测

<!--
- 本地跑了什么命令（pytest / ruff / curl）
- 新增 / 修改了哪些测试用例
- 是否覆盖了 prompt_checklist.md / api_design_checklist.md 的全部项
- 是否需要 nightly / e2e 跑过一遍
- 截图 / 日志（如有）请贴
-->

## 风险

<!--
- 回滚方案是什么（一行命令 / 哪个 commit 退回）
- 影响面：哪些下游服务 / 哪些 Agent / 哪些 API 用户
- 是否涉及硬风控（risk/hard_risk.py）—— 是 → 必须附带 ADR
- 是否需要走灰度 / 开关 / feature flag
- 是否需要更新 CHANGELOG.md / docs/API.md / docs/LAUNCH.md
-->
