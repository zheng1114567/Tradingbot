# 改 / 加新 Prompt · 3 步流程

> 适用：调整现有 Agent 的 `react_prompt` / `fallback_system_prompt` / `role_contract` 等任一字段，或为新场景派生 prompt 变体。
> 对应规约：[AGENTS.md § 3.3 spec](../../AGENTS.md)、[§ 7 改 prompt 不更新 version](../../AGENTS.md)。
> 检查表：[contracts/prompt_checklist.md](../contracts/prompt_checklist.md)。
> **必读**：[`harness/AGENT_CONTEXT.md`](../AGENT_CONTEXT.md)（5 分钟项目快照）

- [ ] **1. 改 spec + bump `version`**：在 `src/advanced_trading_agent/agents/specs.py` 修改对应 Agent 的字段；语义化版本——破坏性变更 +1.0、向后兼容 +0.1、纯文案 +0.0.1；改完过一遍 `prompt_checklist.md` 的 16 项。
- [ ] **2. 跑 few_shot 回归**：在 `tests/` 加 1-2 个 `pytest.mark.network` 用例，喂 3 条 few_shot + 2 条反例断言 (a) 没出现 `reject_phrases`；(b) `boundary_rules` 触发路径走 `failure_modes`；(c) 输出 schema 字段齐。本地不跑全量 CI，等合入后看 nightly。
- [ ] **3. 文档 + PR**：在 `CHANGELOG.md` 加 `Changed: agent/<key> prompt (vX.Y.Z → vA.B.C)`；PR 描述贴 few_shot 输入输出对比（before/after 各 1 条），方便评审一眼看出行为变化。
