# ADR-0001: AgentSkillSpec 升级到 v2 (6 段结构)

- **状态**：已接受
- **日期**：2026-07-31
- **决策者**：Mavis + author

## 上下文

v1 spec 每 Agent 只有 1 句 prompt，LLM 边界模糊、缺兜底、难回滚。具体问题：

- **边界模糊**：没有显式列出"禁止做什么"，LLM 容易越界（例如让 DataAgent 调 LLM、让 RiskAgent 出具体下单指令）
- **缺兜底**：没有 `failure_modes` 字段，节点失败后不知道降级到哪
- **难回滚**：没有 `version` 字段，prompt 改了之后没法 diff 历史版本
- **可测性差**：没有 `input_contract` / `output_contract` 形式化字段，单测只能字符串匹配

受影响的模块（按 [AGENTS.md § 9](../../AGENTS.md) 关键文件位置）：

- `src/advanced_trading_agent/agents/specs.py` — 注册表
- `src/advanced_trading_agent/agents/*.py` — 12 个 Agent 实现
- `tests/test_specs_v2.py` — 6 段 spec 完整性测试
- `harness/contracts/agent_spec.template.py` — 模板

涉及的规约条目：[AGENTS.md § 3.3 Agent 必须有 spec](../../AGENTS.md)。

## 决策

我们将 `AgentSkillSpec` 升级到 v2 6 段结构：

1. `role_contract` — 一句话角色契约（≤ 80 字）
2. `input_contract` — 输入 schema（Pydantic / TypedDict 名称）
3. `output_contract` — 输出 schema
4. `boundary_rules` — 硬边界清单（≥ 3 条）
5. `failure_modes` — 失败模式 + 降级路径
6. `reject_phrases` — 拒答触发短语
7. `few_shot_examples` — 2-3 条正反例（可选）

保留 v1 字段向后兼容；`version` 字段从 `1.0.0` 起步；破坏性变更 +1.0，向后兼容 +0.1。

### 替代方案

**方案 A：把 v1 spec 替换成自由文本段落**（否决）。问题：不可测、不可 diff、prompt 工程师之间风格不一致。
**方案 B：引入 Pydantic 强约束所有 6 段必填**（否决）。问题：早期 Agent 还在迭代，强约束会拖慢节奏。改为"v2 注册时校验 6 段必填，老 v1 spec 通过 `version` 字段识别并允许降级"。

### 影响

- 正面：12 个 Agent 全部升级到 v2.0.0；4 个新 Agent（system / memory / report / approval）注册到 `specs.py`；圆桌规则从 6 条扩到 12 条
- 正面：加 66 个单元测试（`tests/test_specs_v2.py`）覆盖 6 段完整性
- 正面：0 回归（`test_contract` / `test_agents` / `test_system_agent_helpers` 全过）
- 负面：每个新 Agent 注册时多花 ~15 分钟填 6 段（值得）
- 中和：未来回滚成本低 —— `version` 字段允许同时存在 v1 / v2，按 spec 走
- 同步更新：`CHANGELOG.md`（记 v2 升级条目）、`harness/contracts/agent_spec.template.py`（已包含 6 段占位符）
- 测试策略：跑 `pytest tests/test_specs_v2.py` 必须 100% 通过；任何 spec 漏段即 fail
- 监控指标：CI 跑 `pytest -m "not live and not network"`，包含 `test_specs_v2`
