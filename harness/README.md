# Harness · 脚手架说明

`harness/` 给 AI Agent 和人类开发者共用——`contracts/` 放可复用的检查表和模板，`workflows/` 放按场景拆分的 3-7 步流程。所有内容与 [AGENTS.md](../AGENTS.md) § 3 规约、§ 5 必写项一一对应；改完代码若发现本目录没覆盖的新场景，请补 `.md` 而不要把规则塞回 `AGENTS.md`。模板文件（`*.py`）必须 `python -c "import ast; ast.parse(...)"` 通过；流程文件（`*.md`）步骤用 `- [ ]` checkbox。

## 0. AI Agent / 新人 5 分钟快照

**👉 先读 [AGENT_CONTEXT.md](AGENT_CONTEXT.md)** —— 接手本项目必看：
- 项目一句话 + 架构速记
- 必读文件位置（按"想改什么"分组）
- 关键命令（build / test / lint / dev）
- 当前状态（最近 3 次重要改动）
- 不变量 / 已知坑（**改前必读**）
- 给子 agent 派任务的标准结构

子 agent 任务 prompt 的"必读"段统一引用本文，不重复列项目背景。
