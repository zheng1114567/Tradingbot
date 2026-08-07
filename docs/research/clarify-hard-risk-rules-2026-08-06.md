# 设计澄清 · 硬风控新增规则 X 的前置决策

- **文档目的**：在进入 "新增硬风控规则 X" 的 implementer 任务前，把 4 个 Open Question 和 3 个 Gotcha 锁定
- **作者**：architect (Mavis)
- **日期**：2026-08-06
- **适用阶段**：澄清（不是完整 plan；实施 plan 留待 implementer）

---

## Goal

在不动现有硬风控契约的前提下，给"新增硬风控规则 X"明确：
1. **每条 Open Question 的明确决策**（不留 TBD）
2. **3 个关键 Gotcha 的处置方式**（fix-now / fix-later / leave-as-is + 理由）
3. **未来任意新硬规则 X 的可复用 7–10 步接入 checklist**

---

## Deep-Module Decisions

- **Interface shape**：
  - 单元层面 `HardRiskController.check_xxx(self, …) → RiskVerdict` 是稳定公开接口（**不要破**，否则要重写 7 处 callers）；
  - 复合入口 `check_all(...)` 用 keyword args + 默认 None，**新规则必须能在不破坏既有参数顺序的前提下加进去**（每个 check_* 独立接受自己的特定参数，`check_all` 透传，不引入 positional 新参）。
  - LangGraph 节点层 `risk_check_1/2/3` 是 **3 个独立入口**，每个用 `state.get(...)` 拿自己关心的字段；**新规则只接入 1 或 2 个，不要同时进 3 个**（会带来状态键爆炸）。
- **Hidden**：
  - `_record(verdict)` 内部的 `web.metrics.METRICS` side effect 保留在 `check_all()` 路径；`check_xxx()` 单方法永远零 side effect（与既有约束一致）。
  - lazy import `from ..web.metrics import METRICS` 是历史包袱，**新规则不要往里加新 import**。
- **Dependency direction**：
  - `risk/hard_risk.py` ← `graph/risk_nodes.py` ← `agents/system_agent.py`（单向）；新规则只允许向下游暴露 `RiskVerdict` 这一种 DTO，**不要**让 nodes 给 hard_risk.py 传新业务对象。
  - `roundtable/skills/risk.py` 是 prompt 文件，**不要把它当运行时接口**——本澄清顺手把这个错位修了。
- **Test seam**：
  - `HardRiskController(...)` 实例可 new、可注入 `risk_config`（已实现），单测纯同步、无 IO、无 LLM——保持这个特性。
  - `risk_check_1/2/3` 节点可单独 `create_risk_check_xxx()(state)` 调（已实现），返回 `dict[str, Any]`，不依赖 LangGraph runtime。
  - System Agent 的 overlay（`system_agent.py:341`）也可被独立 mock → 单测可注入假 `HardRiskController`。

---

## Non-Goals

- **不改** `SoftRiskController` 的语义或导出。
- **不改** LangGraph state 字段白名单：`agent_evidence` / `agent_tool_calls` / `agent_self_checks`（AGENTS.md §3.5 / harness §7.5）。
- **不**为新规则 X 引入新 LLM 调用——硬风控继续纯代码。
- **不**把 `check_delisting_risk()` 提升为新 graph 节点，复用 `risk_check_1` 的 ST/停牌槽位。
- **不**动 `check_impact_cost` 的 `expected_return_bps <= 0` 旁路语义（Gotcha #4）——这是 Phase 2 的债，本次不动。
- **不**修字段命名混乱 `daily_volume` / `daily_volume_cny` / `amount`（Gotcha #7）——已用 fallback 链兜住，留给数据层整改。

---

## 第 1 部分：4 个 Open Question 的明确决策

### OQ1 · 新规则 X 应归类为 HARD_VETO 还是 SOFT_VETO

- **决策**：**看 X 的业务语义，二选一，但必须在 ADR 里说清楚归类理由**——本次不预先绑定。
- **归类决策规则**（写进 ADR 模板）：
  - **HARD_VETO**：违反交易所规则 / 法律法规 / 流动性归零 / 退市 / 涨跌停不可成交等**客观可验证的硬常量事实**；改这一类 = §3.1 触发。
  - **SOFT_VETO**：依赖阈值 / 经验值 / 上下文语境 / LLM 可推翻的判断（仓位、估值分位、行业集中度等）。
  - **判别口诀**："如果我把这条规则关掉，系统会自损（流动性不足硬性进不去）还是会被 LLM 偷换（仓位上限被推荐放大）？"—— 前者 HARD、后者 SOFT。
  - **例外（法律/规则类）**：法律法规 / 交易所规则（如董监高交易窗口期、信息披露窗口期、内幕信息知情人限制）即使会被 LLM 偷换，**仍归 HARD_VETO**。口诀判的是"工程层"取舍，法律事实不可被工程层让渡。HARD_VETO 的真正不变量是"**客观法律/市场事实**"，不是"自损"——后者只是工程层经验法则。
- **理由**：
  - AGENTS.md §3.1：`hard_risk.py` 是单一事实源；
  - 文件顶部 docstring（hard_risk.py L4–L9）已列出当前 5 条规则，全部归 HARD_VETO；当前实现里把 `check_liquidity` / `check_position_limit` / `check_sector_limit` 标 `SOFT_VETO` 与文档不一致（Gotcha #2）——这条不在 OQ1 决策范围内。
- **影响**：
  - implementer 实施 X 时，**必须**在 ADR 章节 1.1 写"HARD/SOFT 归类理由 + 一句话判别口诀"；
  - 测试要分别断言 `verdict.verdict == HARD_VETO` 或 `verdict.verdict == SOFT_VETO`，**不能只断言 PASS ↔ VETO**；
  - code review 拿这一条作为 §3.1 不可覆盖依据。

### OQ2 · 是否应将 `check_delisting_risk()` 接入 `check_all()`

- **决策**：**是，fix-now。**把 `check_delisting_risk` 接入 `check_all()` 的"前置 4 检查"序列（在 `check_st_status` 之后 / `check_suspension` 之前或之后皆可；推荐放在 `check_suspension` 之后，因为退市是比停牌更严重的失效状态）。
- **理由**：
  - 当前 `check_delisting_risk` 定义存在（hard_risk.py L83–L92）但 `check_all()` 调用的 checks 列表里**没有**这一项（L266–L275），形成 unused 死代码；
  - `risk_check_1` 在 `risk_nodes.py:67–77` 调 `check_all(...)` 并传 `delisting_list=risk_data.get("delisting_list")`——但这个参数被 silently 忽略；
  - `tests/test_risk_nodes.py:49–65` 的 `test_delisting_stock_hard_veto` 是**假阳性**：它把退市股塞进 `st_list` 来模拟退市路径，**从未真正走过 `check_delisting_risk`**——这正是 ADR-0012 §6 同款的"测试盲区 + 静默失效"模式；
  - AGENTS.md §3.1：硬风控不可覆盖，但同时要求**实现和文档一致**——这里文档说"非 ST, 非停牌, 非退市风险"（hard_risk.py L4），三件事并列，但实现只做前两件，第三件 silent drop。
- **影响**：
  - 让 `check_all()` 真覆盖 docstring 5 条规则的第 2 条；
  - 给 `test_delisting_stock_hard_veto` 重写（或新增）一个真正走 `delisting_list` 的回归用例；
  - 见 Part 2 G1。

### OQ3 · 新规则需要接入哪个节点（risk_check_1/2/3 + System Agent overlay）

- **决策**：**绝大多数情况接入 `risk_check_1`（分析前）或 `risk_check_3`（裁定前）二选一；极少情况下两者都接。**永远别无脑接 `risk_check_2`，更不要同时接 3 个。
- **节点职责对照表**（**写进 ADR 模板**）：

| 节点 | 时间点 | 检查对象 | 输出消费方 | 新规则 X 的归属判别 |
|------|--------|---------|-----------|------------------|
| `risk_check_1` | Round 1（分析）前 | ST / 停牌 / 退市 | 早停图（`graph/conditional.py`）| "标的根本不该被分析"——身份/资格类 |
| `risk_check_2` | Round 1 后 / Round 2 前 | 涨跌停 / 流动性 / 熔断 / 集合竞价异常 | System Agent 输入，影响 Round 2 讨论 | **市场级可执行性**（涨跌停 / 流动性 / 熔断 / 集合竞价异常 / 停牌扩展）——超出此范围的可执行性子类需在 ADR 单独论证归类 |
| `risk_check_3` | System Agent 裁定前 | 冲击成本 / 仓位 | System Agent 终裁，不可覆盖 | "裁定层面的强制约束"——成本/规模/累计类 |
| System Agent overlay (system_agent.py:341) | LLM 给完推荐后、最终输出前 | 重新跑 `check_all` | 终裁 IRREVERSIBLE | 已经由 `risk_check_3` 覆盖；**不要重复加同一条规则** |

- **判别口诀**：
  - 标的**身份/资格**问题（ST、退市、风险警示、立案调查）→ `risk_check_1`；
  - 标的**市场级可执行性**（涨跌停、流动性、熔断、集合竞价异常、停牌扩展）→ `risk_check_2`（已有范围，新增子类需在 ADR 论证）；
  - 标的**经济性**（冲击成本、仓位、行业集中度、估值过热）→ `risk_check_3`；
  - **不在** `risk_check_3` 跑过、且只针对终裁层约束的规则 → **可以**加到 System Agent overlay（overlay 是 `check_all()` 全集护栏，不是 `risk_check_3` 镜像）；但需要在 ADR 显式说明"非标准路径"。
- **理由**：
  - `graph/conditional.py`（L1–L30）只在 `risk_check_1` / `risk_check_3` 的 verdict 上做条件路由，`risk_check_2` 不进条件分支——硬风控早期终止必须走 `risk_check_1` 或 `risk_check_3`；
  - `system_agent.py:341` 已经无条件调 `check_all(...)` 做 position overlay，**这不是新规则插入口**，而是 `risk_check_3` 的镜像护栏；
  - `risk_check_2` 的输入字段不一致问题（`daily_volume` / `daily_volume_cny` / `amount` 三种 key 兼容，risk_nodes.py L130–L137）正在靠 fallback 链兜住，把规则塞到这里只会让 fallback 更脆。
- **影响**：
  - implementer 加 X 时第一件事就是选节点；
  - 测试要分别覆盖"节点单测 + check_all 单测 + 跨节点工作流路由（如适用）"；
  - 选错节点 = 字段缺数据流 / 输入不可达 / 早停失效。

### OQ4 · ADR 编号与触发条件

- **决策**：**新增 ADR-0021 强制**（G1 修复型 ADR 占 0020，rule X 业务新增接 0021），命名约定 `docs/ADR/0021-<rule-x-name>.md`；状态 `Proposed` → review → `Accepted`。
- **理由**：
  - AGENTS.md §3.1 + harness §7.1：改 `hard_risk.py` 必须有 ADR；
  - 现有最新 ADR 编号 = 0019（`docs/ADR/`），G1 fix-now 占 0020，新规则 X 接 0021；
  - 即使规则 X 只是在 `check_all()` 加一行参数透传（不动业务阈值），只要动了 hard_risk.py 就触发 ADR——**这条规约不能松**。
- **影响**：
  - implementer 第一步就是 fork `0000-template.md`，命名为 `0021-<rule-x-name>.md`，章节顺序按模板；
  - ADR 必须列出：业务动机 / 阈值来源（数据 / 法规 / 历史回测）/ HARD vs SOFT 归类理由（见 OQ1）/ 节点接入理由（见 OQ3）/ 回滚方案；
  - PR 描述里要 link 这个 ADR。

---

## 第 2 部分：3 个关键 Gotcha 的处置

### G1 · `check_delisting_risk()` 未接入 `check_all()`

- **处理建议**：**fix-now**，与 OQ2 同源。
- **修法**（给 implementer 方向）：
  - 在 `check_all()` 的前置 `checks` 列表里追加一项：
    ```python
    (
        "退市风险检查",
        lambda: self.check_delisting_risk(code, delisting_list),
    ),
    ```
    推荐位置：`check_suspension` 之后、`check_limit_up_down` 之前。
  - 复用现有 `_record()` 路径，无需新增 metrics side effect（保留 lazy import）。
  - **重写**原 `test_delisting_stock_hard_veto`：删除/重命名旧 test name；新增的 `delisting_list` 用例用新函数名（如 `test_delisting_risk_via_delisting_list_hard_veto`），**禁止**保留旧假阳性测试名（避免下一个维护者看到绿测试误以为退市检查在工作）。
  - 在 `tests/test_risk.py` 补 `check_all()` 集成用例（`delisting_list=[code]` → HARD_VETO）。
- **理由**：同 OQ2。

### G2 · 流动性 SOFT_VETO 与文件顶部注释"HARD"命名不一致

- **处理建议**：**fix-later**，独立 ADR 留 Phase 2 整改。
- **理由**：
  - `check_liquidity()` 实际跑 SOFT_VETO（hard_risk.py L100–L109），文件 docstring（L4）却写"日成交额 ≥ 1000万"与其他硬规则并列——这是文档/实现漂移；
  - 但**当前 SOFT_VETO 行为被 `risk_check_2` 和 System Agent 真正消费**，下游拿到的就是这个值；改名 / 改语义会动 7+ 处 callers + 4 个测试文件 + 1 个 skill prompt，影响面太大；
  - 类似的"`check_position_limit` / `check_sector_limit` 业务上应该是硬约束但实现成 SOFT"也是同一类问题，一起留给 Phase 2 ADR。
- **TODO（不在本次 scope）**：开 ADR 草稿 `0022-risk-veto-tier-consistency.md`，提议：
  - 把文件顶部 docstring 改成"硬规则：仅 ST/停牌/退市/涨跌停/冲击成本；软规则：流动性/仓位/板块仓位；其他由 SoftRiskController 评估"；
  - 给 `check_liquidity` 的 verdict 加迁移周期（如保留 SOFT_VETO 输出但加 `effective_hard=True` flag，新字段标 deprecated）；
  - 整改窗口：等下一个 minor release。

### G3 · `run_hard_risk_check`（及 `check_policy_reverse_risk`）在 prompt 中但代码不存在

- **处理建议**：**fix-now**，但跟 X 不在同一个 commit。
- **调研扩展**（**这是 scout 漏报的额外发现**）：
  - `roundtable/skills/risk.py:28` 把 `run_hard_risk_check` 和 `check_policy_reverse_risk` 列在 Risk agent 的 input_contract 工具清单；
  - 但 `tool_nodes/registry.py:67` 给 Risk agent 的白名单是 `()`（空），意为 Risk agent **不允许调任何工具**；
  - `grep -rn "run_hard_risk_check"` 全仓库**只有 prompt 那 1 处**——`hard_risk.py` 里没有对应实现，registry 里没有 entry。
- **修法**：
  - 从 `roundtable/skills/risk.py` 的 `input_contract` 段落中**移除这两个工具名**（prompt 残留 / 错位幻觉）；
  - 同时检查 `roundtable/skills/*.py` 5 份 skill（market/event/analysis/risk/moderator），把每个写在 input_contract 里但 registry 里查不到的 tool 全部清掉；
  - 加 1 个 CI-friendly 测试：每个 skill 的 `input_contract` 中出现的所有工具名都必须 `in _TOOLS_BY_NAME`（防止下次再漂）。
- **理由**：
  - AGENTS.md §3.5 工具白名单：调未注册工具 = 拒答；prompt 鼓励 LLM 去调一个不存在的工具，会让 LLM 输出"我调用了 run_hard_risk_check"→ 实际从未发生 → 与 ADR-0012 §2 同款的"静默失效"反模式；
  - Risk agent 的白名单是 `()`，整体设计就是"Risk agent 不调外部工具，只看 tier2 输入 + 自己推演"——这与 `Risk Agent 3 步 (流动性→估值分位→政策反向)` 的 thinking_template 自洽。
- **独立 commit 理由**：这是文档维护债，跟业务规则 X 解耦；混进 X 的 commit 会让 review 难度叠加。

---

## 第 3 部分：未来新增硬风控规则 X 的标准接入 checklist

> 这份 checklist 用于"加任何一条新硬规则"或"加任何一条新增风险数据驱动的检查"。
> 每步独立可提交，每步都有验证命令。

### Step 1 · 立项与 ADR

- [ ] **新 ADR**：从 `docs/ADR/0000-template.md` fork，写 `docs/ADR/0021-<rule-x-name>.md`（取当前最大已占用编号 +1；G1 fix-now 已占 0020）。
- [ ] ADR 章节 1 必填：
  - 业务动机（**为什么需要这条**）
  - 阈值来源（法规 / 交易所规则 / 历史回测 / 业务方需求）+ 引用文档
  - **归类决策**：HARD_VETO 还是 SOFT_VETO，引用 §3.1 判别口诀（见 OQ1）
- [ ] **未通过 ADR review 前不动代码**。

### Step 2 · 在 `hard_risk.py` 加 `check_xxx()` 单方法

- [ ] 文件：`src/advanced_trading_agent/risk/hard_risk.py`
- [ ] 方法签名：`def check_xxx(self, …) -> RiskVerdict`——**永远返回 dataclass，零 side effect**（与既有约束一致）。
- [ ] 所有阈值从 `risk_config` 读，构造函数里加 `xxx_threshold` 字段（参考 `self.min_volume`）。
- [ ] 不要往里 import `web.metrics` 或 `web.*`——side effect 留给 `check_all()` 的 `_record()`。
- [ ] 单元测试：`tests/test_risk.py` 或新建 `tests/test_hard_risk_<rule_x>.py`：
  - PASS case（阈值内）
  - VETO case（超阈值）
  - 边界（`==` 阈值、`+eps`、`-eps`）
  - 输入缺失 → PASS（**不**在 `check_xxx` 内自作主张翻 SOFT，留给节点层处理）

### Step 3 · 接入 `check_all()`（如有需要）

- [ ] **判别**：X 在 `check_all()` 的整体合规里是否属于"硬性事实"（如退市）？
  - **是** → 加进 `checks` 列表（参考 G1 的退市修复）。
  - **否**（X 仅在特定节点生效或参数集不通用）→ **不要硬塞进 `check_all()`**，留给节点层显式调用。
- [ ] 不破坏既有 positional args；新参数一律 keyword default。
- [ ] 集成测试：`tests/test_risk.py` 补 `check_all(...)` 端到端 PASS / VETO 用例。

### Step 4 · 在 `config.py` 加默认阈值

- [ ] 文件：`src/advanced_trading_agent/config.py`，查找 `risk_config` 块（L168 附近）。
- [ ] 加一行 key: `rule_x_xxx_threshold: <value>`，带注释说明来源（引用 ADR）。
- [ ] 在 `.env.example` 同步加 `ATA_RISK_RULE_X_XXX_THRESHOLD=<value>`（如果可被 env 覆盖）。
- [ ] 验证：`grep -n rule_x config.py` 应见 1 行 + 1 行注释。

### Step 5 · 接到正确的 LangGraph 节点

- [ ] 文件：`src/advanced_trading_agent/graph/risk_nodes.py`
- [ ] **节点选择**（按 OQ3 判别口诀）：
  - 身份/资格类 → `create_risk_check_1`
  - 可执行性类（仅限涨跌停/流动性）→ `create_risk_check_2`（**慎用**）
  - 经济性类（成本/规模/累计）→ `create_risk_check_3`
- [ ] **不要**碰 System Agent overlay（`system_agent.py:341`）——它跟 `risk_check_3` 重复，**新增规则只加到节点 X，不加到 overlay**。
- [ ] 处理"数据缺失"：参考 `risk_nodes.py:42–63` 的 SOFT_VETO fallback，不要抛异常。
- [ ] 节点测试：`tests/test_risk_nodes.py` 新增用例覆盖 PASS / VETO / 缺失数据三种状态。

### Step 6 · Workflow 接入（条件路由）

- [ ] 文件：`src/advanced_trading_agent/graph/conditional.py`（**通常不需要改**——现有 `conditional.py` 已对 `risk_check_1` / `risk_check_3` 的 `HARD_VETO` 做了早停路由，新规则走现成路径即可）
- [ ] **只有**当新规则的 verdict 类型不是现有 `HARD_VETO` / `SOFT_VETO` / `PASS` 三态之一、或需要新增分支时，才需要修改 `conditional.py`
- [ ] 如果改了：跑 `tests/test_workflow.py::test_<rule_x>_terminates_workflow` 验证 HARD_VETO 早停
- [ ] **不要**给 `risk_check_2` 加条件路由（`risk_check_2` 无早停路径，且其 fallback 链已经脆——见 OQ3 节点表）

### Step 7 · 测试矩阵（必跑）

- [ ] 单元：`tests/test_risk.py::test_check_xxx_*`（已有模式，至少 4 个 case）
- [ ] 边界：`tests/test_risk_edge.py::test_check_xxx_boundary_*`（参考 `tests/test_risk_edge.py:80–91`）
- [ ] 节点：`tests/test_risk_nodes.py::test_<risk_check_n>_<rule_x>_*`（PASS / VETO / 缺失数据 / 与其他规则组合）
- [ ] 工作流：`tests/test_workflow.py`（只在加路由时必需）
- [ ] System Agent overlay：`tests/test_system_agent_helpers.py`（**只在判定需要覆盖时**；本次默认不加）
- [ ] 终裁测试：`tests/test_agents.py`（验证硬 veto 在终裁 IRREVERSIBLE）

### Step 8 · 文档同步

- [ ] **CHANGELOG.md**：加一行 `### Added · <rule_x>` 简述。
- [ ] **AGENTS.md**：如果动到不变量，写 §3（必守规约）+ §7（必做测试）。
- [ ] **harness/AGENT_CONTEXT.md**：动到 §7.1 不变量时写一条新坑。
- [ ] **量化交易方案设计.md**：在风控章节追加 X 的业务语义（如果有这一章）。

### Step 9 · ADR 收口

- [ ] ADR `Proposed` → review → `Accepted`。
- [ ] PR 描述里 link ADR。
- [ ] CHANGELOG.md 同步 ADR 编号。

### Step 10 · 验证 Plan（必跑）

```powershell
# 激活 venv (Windows)
$env:Path = ".\.venv\Scripts;$env:Path"

# 静态检查
ruff check .

# 单测（默认集合，不含 live / network / e2e / slow）
pytest -m "not live and not network and not e2e and not slow" --tb=short

# 命中规则 X 的专门测试（先 -k 再 -v）
pytest tests/test_risk.py tests/test_risk_edge.py tests/test_risk_nodes.py -k "rule_x or check_xxx" -v

# 整链路 workflow 验证
pytest tests/test_workflow.py::test_workflow_completes_after_hard_veto -v
```

预期：
- `ruff check .` 0 errors
- 所有单测通过
- `--k` 过滤的 X 相关用例全绿

---

## Files to Modify

> 全部 *当前明确需要改动* 的文件；如果 G1 / G3 的 fix-now 决定在加 X 之前先单独立 commit，下表并列两条线。

### 直接跟 X 相关的（待 implementer 接到任务后填具体路径）

- `src/advanced_trading_agent/risk/hard_risk.py` — 加 `check_xxx()` 方法
- `src/advanced_trading_agent/config.py` — 加 `risk_config.<rule_x>` 默认值
- `src/advanced_trading_agent/graph/risk_nodes.py` — 接到所选节点
- `src/advanced_trading_agent/graph/conditional.py` — **只有** `risk_check_1` / `risk_check_3` 才动
- `docs/ADR/0021-<rule-x-name>.md` — 新建
- `CHANGELOG.md` — 加条
- `tests/test_risk.py` / `tests/test_risk_edge.py` / `tests/test_risk_nodes.py` — 加测试

### G1 fix-now（独立 commit 推荐）

- `src/advanced_trading_agent/risk/hard_risk.py` — `check_all()` 的 checks 列表加 `check_delisting_risk`
- `tests/test_risk.py` — 补 `check_all(delisting_list=...)` 集成用例
- `tests/test_risk_nodes.py` — 重写 `test_delisting_stock_hard_veto`（或新增真正走 delisting_list 的回归测试）
- 触发 ADR？**是**，建议写 `0020-risk-delisting-check-all-wiring.md`（修复型 ADR，参考方案 A），便于回溯；状态 `Accepted`

### G3 fix-now（独立 commit 推荐）

- `src/advanced_trading_agent/roundtable/skills/risk.py` — `input_contract` 删 `run_hard_risk_check` / `check_policy_reverse_risk`
- `src/advanced_trading_agent/roundtable/skills/{market,event,analysis,moderator}.py` — 同样扫描（如果有同类漂移）
- `tests/` — 加 1 个 contract test：枚举每个 skill 的 input_contract，断言所有工具名都在 `_TOOLS_BY_NAME`
- **不**触发 ADR（纯 prompt 维护债，commit message 写 `docs(roundtable): remove stale tool names from risk skill prompt`）

### G2 fix-later

- 无；开 ADR 草稿 `0022-risk-veto-tier-consistency.md`，状态 `Proposed`，留 Phase 2 整改。

---

## Risks

- **R1：X 的归类（HARD vs SOFT）模糊**—— mitigation：ADR 章节 1.1 必填归类理由 + 引用 OQ1 判别口诀；PR review 卡这一关。
- **R2：选错节点导致状态键不匹配 / 输入字段缺失**—— mitigation：节点选择走 OQ3 决策表 + dev 在实施前先列出 `state.get(...)` 调用清单并 mock；测试必须覆盖 3 种状态。
- **R3：`check_delisting_risk` 真接入后，旧测试假阳性暴露 → 测试得重写**—— mitigation：**必须**重写并删除旧 `test_delisting_stock_hard_veto`（禁止"或新增"——保留假阳性测试名会让下次维护者误以为退市检查在工作）；新用例用新函数名；单独立 commit，PR description 显式标"测试语义变更"。
- **R4：G3 修 prompt 时漏掉其他 4 个 skill 的同类漂移**—— mitigation：实施前先 `grep -rn "tools)" src/advanced_trading_agent/roundtable/skills/` 把所有 input_contract 工具名枚举出来。
- **R5：metrics 双重计数**—— mitigation：**两条路二选一**，不可混合。①如果 X 进 `check_all()` → 严格走 `check_all()` 内的 `_record()`；②如果 X 仅在节点层生效 → 节点函数显式调一次 `controller._record(verdict)`（与现有 `risk_check_1/2/3` 模式一致；若现有节点本来就不报 metrics，X 也别破例）。**禁止**节点层自己又调 `check_xxx()` 又调 `_record()` 二次触发。
- **R6：AGENTS.md / harness 文档漏改**—— mitigation：Step 8 文档同步做最后关卡，没改就别 merge。

---

## ADR Triggered?

- **ADR required**：**是**，新增 `docs/ADR/0021-<rule-x-name>.md`（待 X 命名）。
- **建议状态**：`Proposed`
- **顺便建议**：
  - `0020-risk-delisting-check-all-wiring.md`（G1 fix-now 修复型 ADR）
  - `0022-risk-veto-tier-consistency.md`（G2 fix-later 整改型 ADR，草稿状态）

---

## Verification Plan

implementer 实施完 X 后**必须**跑以下并 paste 输出：

- [ ] `ruff check .` → 0 errors
- [ ] `pytest -m "not live and not network and not e2e and not slow" --tb=short` → 全绿
- [ ] `pytest tests/test_risk.py tests/test_risk_edge.py tests/test_risk_nodes.py -v` → 全绿
- [ ] `pytest tests/test_workflow.py -v`（如果改了 conditional.py）→ 全绿
- [ ] `pytest tests/test_system_agent_helpers.py -v`（仅在需要 System Agent 覆盖测试时）→ 全绿
- [ ] `pytest tests/test_agents.py::test_final_decision_* -v` → 全绿
- [ ] `git status` → clean 或只剩本次预期改动
- [ ] ADR 文件存在：`ls docs/ADR/0021-*` → 命中
- [ ] CHANGELOG.md 含本次改动

## 各 Open Question 的验证方式

| 决策 | 验证命令 |
|------|---------|
| OQ1 归类 | `pytest tests/test_risk.py -k "xxx" -v` 断言 `verdict.verdict` 字段为 `HARD_VETO` 或 `SOFT_VETO` |
| OQ2 退市接入 | `pytest tests/test_risk_nodes.py::TestRiskCheck1::test_delisting_stock_hard_veto -v` 走真正 `delisting_list` 路径 |
| OQ3 节点选择 | `pytest tests/test_workflow.py::test_workflow_routes_on_hard_veto_at_risk_check_<n> -v` |
| OQ4 ADR | `cat docs/ADR/0021-*.md \| head -50` 含 1.1 归类理由 + 节点选择理由 |

---

## Open Questions

**剩下唯一的"未知"是 X 本身是什么**——这是产品 / 业务方的输入，不是 architect 能决定的。实施时 implementer 第一步是找产品对清楚 X 是什么 + 阈值来源 + HARD/SOFT 倾向，然后写进 ADR 章节 1。

---

## Corrections to Scout

1. **G3 实情比 scout 报告更广**：`run_hard_risk_check` 之外，`check_policy_reverse_risk` 同样在 `roundtable/skills/risk.py:28` 列出但代码不存在，且这两个工具根本不在 Risk agent 的白名单（`tool_nodes/registry.py:67` 给 Risk 的白名单是 `()`）——这意味着即使 prompt 改写，真去调也会被拒。修法必须把 prompt 残留和 registry 漂移一起扫。

2. **G1 不只"`check_delisting_risk` 未接入"，还有假阳性测试掩护问题**：`tests/test_risk_nodes.py:49–65` 的 `test_delisting_stock_hard_veto` 把退市股塞进 `st_list` 来"通过测试"——这是 ADR-0012 §6 同款的"测试盲区 + 静默失效"反模式。G1 fix-now 必须同时：
   - 把 `check_delisting_risk` 真接入 `check_all()`
   - 重写（**或新增 1 个真正走 `delisting_list` 的回归用例**），不能继续靠 ST list 伪装。

3. **G5（METRICS）描述部分准确**：`check_xxx()` 单方法无 side effect 是事实，但 `_record()` 是被 `check_all()` 早返回 + 退出两处都调；新规则接进 `check_all()` 后**必须**确认走 `_record()` 路径，否则 metrics 会与既有规则不一致（已观察到的失败模式）。

4. **G7 描述需补字段统一建议**：`risk_check_2` 用 `daily_volume`，`risk_check_3` 用 `risk_data.get("daily_volume")`（同一字段，未做 fallback），`risk_check_1` 不读 volume——这是数据契约问题，与 X **可能相关**：如果 X 用到 volume 类字段，decision table 必须显式标。

5. **未在 scout 报告里**但应当留意：`config.py:168` 注释写"max_total_pct: 总仓位 ≤ 60%"，但代码里 `check_position_limit` 的判断是 `current + proposed > max_total_pct`，并未把"当前已有 60% 仓位后再加仓"和"一次性加到 60%"区分开——同样留 Phase 2。
