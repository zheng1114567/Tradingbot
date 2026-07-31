# Prompt 检查表

> 写新 prompt / 改现有 prompt 前过一遍。改完跑 `pytest -m "not live and not network"` 验证 few_shot 回归。
> 对应规约：[AGENTS.md § 3.3 Agent 必须有 spec](../../AGENTS.md)、[§ 6.3 文档](../../AGENTS.md)。

- [ ] **v1 字段填齐**：`key` / `display_name` / `fallback_system_prompt` / `react_prompt` / `roundtable_focus` 全部非空
- [ ] **v2 6 段都写**：`role_contract` / `input_contract` / `output_contract` / `boundary_rules` / `failure_modes` / `reject_phrases`（`few_shot_examples` 至少 1 正 1 反）
- [ ] **`role_contract` 1-3 句**：明确「我是谁、只做什么、不做什么」，不超过 3 句
- [ ] **`input_contract` 列工具**：把 `tool_nodes/registry.py` 里白名单的工具名逐个写出，未注册的不能引用
- [ ] **`output_contract` 给 schema**：字段名 + 类型 + 取值范围（如 `market_state ∈ {冰点,低迷,正常,温热,高潮}`）
- [ ] **`boundary_rules` 编号 + 不可覆写**：每条用「不可」/「必须」/「强制」字样，编号从 1 开始
- [ ] **`failure_modes` 用 IF…THEN…**：每条都给出「检测条件 + 兜底动作」，不要写"见仁见智"
- [ ] **`reject_phrases` 覆盖典型越界**：`建议买入` / `目标价` / `满仓` / `抄底` / `突破` 至少 3 个
- [ ] **`few_shot_examples` 至少 1 正 1 反**：正例展示正常路径，反例展示边界条件下的强制降级
- [ ] **`version` 语义化**：起步 1.0.0；破坏性变更 +1.0；向后兼容 +0.1；改 prompt 必 bump
- [ ] **不引用未注册数据**：未在 `input_contract` 写出的字段，禁止在 prompt 里让 LLM 读取
- [ ] **数据不足显式说**：缺失分支必须有"数据不足"字样，不允许 LLM 补造
- [ ] **不与硬风控冲突**：market agent 的 `position_cap` 必须服从 `SENTIMENT_POSITION_CAP` 映射
- [ ] **不引入角色外职责**：每个 Agent 第一行 `role=XXX`，禁止扮演其他 Agent 或 Moderator
- [ ] **token 预算合理**：单轮发言 ≤ 2000 token，圆桌全程 ≤ 15000 token
- [ ] **更新 CHANGELOG.md**：在 `[Unreleased]` 或对应版本加 `Changed: agent/<key> prompt` 一行
