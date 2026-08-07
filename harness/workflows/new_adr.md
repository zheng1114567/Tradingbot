# 写新 ADR · 6 步流程

> 适用：任何"不可逆或长期有效"的架构决策 —— 改 `risk/hard_risk.py`（强制）、
> 改 API 契约、新增 Agent、引入新依赖、删除/重构核心模块、改圆桌规则。
> 对应规约：[AGENTS.md § 3 必守规约](../../AGENTS.md)（违反需写 ADR）、[§ 5 必写](../../AGENTS.md)。
> 模板：[docs/ADR/0000-template.md](../../docs/ADR/0000-template.md)（禁止复用编号）。
> **必读**：[`harness/AGENT_CONTEXT.md`](../AGENT_CONTEXT.md)（5 分钟项目快照）

- [ ] **1. 先确认真的需要 ADR**：查 [AGENTS.md § 3](../../AGENTS.md) —— 硬风控改动必写；
  API/Agent/依赖改动建议写。一次性 bugfix、纯文案、内部重构（行为不变）不需要。
- [ ] **2. 占号**：`ls docs/ADR/ | sort | tail -3` 看最大编号，取 `NNN = 最大 + 1`。
  复制 `0000-template.md` → `docs/ADR/NNN-short-name.md`，改标题（中文一句话）。
- [ ] **3. 填 4 段**：`状态(草案)` / `上下文` / `决策` / `替代方案 ≥ 1 + 否决理由` / `影响`。
  决策必须可量化 —— 引用实测数据（延迟 / 准确率 / token 成本 / 覆盖率），不要只写"更优"。
  关联规约写清：强化 / 补充 / 替代哪条（如 `ADR-0021` 关联 `§3.2`）。
- [ ] **4. 同步文档**：在 `影响` 段列出需要同步更新的文件（CHANGELOG / README / docs/API.md /
  docs/LAUNCH.md / harness/contracts/* / Agent spec key 列表），并逐项执行。
- [ ] **5. 自检**：`AGENTS.md §3.4` 圆桌规则、`§3.1` 硬风控、`§3.3` spec 版本号如有涉及，
  确认新 ADR 与现有规约不冲突；有冲突 → 在 ADR 里写明"替代/修订旧规约"并更新旧文档。
- [ ] **6. 评审 + 落地**：PR 描述 link 本 ADR；改硬风控的 ADR 必须过 `reviewer` 审查
  （两轴：spec 是否符合规约 / 质量是否经得起推敲）；合入后把 `状态` 改 `已接受`，
  并同步 `CHANGELOG.md`（`Docs: ADR-NNN` 一行）。

> 参考实例：`docs/research/clarify-hard-risk-rules-2026-08-06.md` 记录了一次
> scout → architect → reviewer 多轮澄清 + 终审的完整 ADR 前置流程。
