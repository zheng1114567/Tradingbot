# 加新 Agent · 7 步流程

> 适用：加第 N 个领域 Agent（圆桌席位 / 流水线节点皆可）。
> 对应规约：[AGENTS.md § 3.3 Agent 必须有 spec](../../AGENTS.md)、[§ 3.5 工具白名单](../../AGENTS.md)、[§ 5 必写](../../AGENTS.md)。
> 模板：[contracts/agent_spec.template.py](../contracts/agent_spec.template.py)、检查表：[contracts/prompt_checklist.md](../contracts/prompt_checklist.md)。
> **必读**：[`harness/AGENT_CONTEXT.md`](../AGENT_CONTEXT.md)（5 分钟项目快照）

- [ ] **1. 写 1-2 段 RFC**：在 PR 描述里说清『这个 Agent 解决什么、为什么不能由现有 Agent 兼任、它的硬边界是什么』。如果与现有 Agent 职责重叠 → 改老 Agent 而不是新增。
- [ ] **2. 复制 `contracts/agent_spec.template.py`**：填 v1 五字段 + v2 六段 + `version=1.0.0`，跑 `python -c "import ast; ast.parse(open('src/advanced_trading_agent/agents/specs.py').read())"` 确认语法。
- [ ] **3. 注册到 `src/advanced_trading_agent/agents/specs.py::AGENT_SKILLS`**：用 `key` 作字典 key；同步加到 `list_agent_keys()` / `require_full_v2_spec()` 测试覆盖。
- [ ] **4. 注册工具到 `src/advanced_trading_agent/tool_nodes/registry.py`**：每个工具名都要在白名单里；未注册的工具被调用 = 拒答。同步更新 `tool_nodes/__init__.py` 的导出。
- [ ] **5. 写 `tests/test_<agent_key>.py`**：至少覆盖 3 类——(a) 6 段 spec 不缺失；(b) `failure_modes` 触发路径；(c) `reject_phrases` 过滤路径。标记 `@pytest.mark.network` / `live` 视情况。
- [ ] **6. 接入图 / 圆桌（如适用）**：在 `src/advanced_trading_agent/graph/` 加节点；圆桌席位改 `roundtable/seats.py` 并加 `role=XXX` 守门。
- [ ] **7. 文档三件套**：更新 `CHANGELOG.md`（`Added: agent/<key>`）、`README.md` 架构图（§ 2）、如改了硬风控行为另写 `docs/ADR/NNN-<title>.md`。PR 走 `.github/PULL_REQUEST_TEMPLATE.md`。
