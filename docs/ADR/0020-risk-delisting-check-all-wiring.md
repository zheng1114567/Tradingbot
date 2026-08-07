# ADR-0020: 将 check_delisting_risk 接入 check_all 前置检查序列

| 字段     | 值                                            |
| -------- | ---------------------------------------------- |
| 状态     | Accepted                                       |
| 日期     | 2026-08-07                                     |
| 类型     | 修复型（G1 fix-now）                           |
| 影响范围 | `risk.hard_risk`, `graph.risk_nodes`, `tests/test_risk.py`, `tests/test_risk_nodes.py` |
| 关联     | §3.1 硬风控不可覆盖（单一事实源）; 设计澄清 `docs/research/clarify-hard-risk-rules-2026-08-06.md` Part 2 G1 / OQ2; ADR-0012 §6 测试盲区反模式 |

## 1. 上下文（背景）

`check_delisting_risk()` 已在 `risk/hard_risk.py` L83–L92 定义：

```python
def check_delisting_risk(
    self, code: str, delisting_list: list[str] | None = None
) -> RiskVerdict:
    """退市风险检查"""
    if delisting_list and code in delisting_list:
        return RiskVerdict(
            verdict=RiskVerdictType.HARD_VETO,
            reasons=[f"{code} 有退市风险"],
        )
    return RiskVerdict()
```

但存在 3 层静默失效，构成"实现与文档不一致 + 测试盲区"的叠加：

1. **未接入**：`check_all()` 的 checks 列表只有 ST / 停牌 / 涨跌停 3 项，
   `delisting_list` 形参被接收（签名 L260）但从未被任何 check 消费 → silent drop。
2. **节点层传了但被忽略**：`graph/risk_nodes.py` 的 `risk_check_1`（分析前，
   身份/资格类检查）已传 `delisting_list=risk_data.get("delisting_list")`，
   但该参数进 `check_all()` 后无任何效果 —— 退市股会以 PASS 通过硬风控早停。
3. **假阳性测试掩护**：`tests/test_risk_nodes.py` 的旧
   `test_delisting_stock_hard_veto` 把退市股塞进 `st_list` 来"模拟"退市，
   `delisting_list` 传空列表 —— 该测试从未真正执行 `check_delisting_risk`，
   是 ADR-0012 §6 同款的"测试盲区 + 静默失效"反模式。

违反点：`hard_risk.py` 顶部 docstring 把"非 ST, 非停牌, 非退市风险"并列
（规则 2），但实现只覆盖前两项，第三项被静默丢弃 —— §3.1 要求"实现和文档一致"，
此处漂移。

## 2. 决策

**将 `check_delisting_risk` 接入 `check_all()` 的前置 checks 序列**，位置在
`check_suspension`（停牌检查）之后、`check_limit_up_down`（涨跌停检查）之前
—— 退市是比停牌更严重的失效状态，应更早触发 HARD_VETO 早停。

```python
checks = [
    ("ST/退市检查", lambda: self.check_st_status(code, st_list)),
    ("停牌检查", lambda: self.check_suspension(code, suspended_list)),
    (
        "退市风险检查",
        lambda: self.check_delisting_risk(code, delisting_list),
    ),
    (
        "涨跌停检查",
        lambda: self.check_limit_up_down(is_limit_up, is_limit_down, direction),
    ),
]
```

具体决策点：

- **归类**：HARD_VETO（不可覆盖）。退市风险属于"客观可验证的硬常量事实"
  （交易所退市风险警示名单），判别口诀："如果我把这条规则关掉，系统会自损
  还是会被 LLM 偷换？" —— 退市是客观法律/市场事实，不可被工程层让渡（OQ1 例外类）。
- **接入位置**：只接 `check_all()`（R5 mitigation 路径 ①）。`risk_check_1` 已
  通过 `check_all` 透传 `delisting_list`，无需改节点层；`risk_check_2/3` 不新增
  该参数（OQ3：身份/资格类只归 `risk_check_1`）。
- **side effect**：复用 `check_all()` 内既有 `_record()` 路径（HARD_VETO 早返回
  处自动触发），**不**新增 metrics 调用、**不**新增 import（保留 lazy import 历史包袱）。
- **测试语义变更**：删除/重命名旧假阳性测试 `test_delisting_stock_hard_veto`，
  新增真正走 `delisting_list` 的回归用例（R3 mitigation，禁止保留假阳性测试名）。

### 替代方案

| 方案 | 否决理由 |
|------|----------|
| 只改 `risk_check_1` 节点显式调 `check_delisting_risk`，不进 `check_all` | ① `check_all` 是 System Agent overlay（`system_agent.py:341`）的全集护栏，漏掉会导致终裁层仍对退市股放行；② 与 docstring 规则 2 的三项并列仍不一致；③ 引入第二处调用点，metrics 走 R5 路径 ② 与既有规则不一致 |
| 保留旧假阳性测试 + 新增真实路径测试 | R3 明确禁止 —— 保留假阳性测试名会让下次维护者看到绿测试误以为退市检查在工作 |
| 不写 ADR（改动仅一行 lambda） | §3.1 触发条件："只要动了 hard_risk.py 就触发 ADR" —— 规约不能松 |

## 3. 影响

### 正面

- `check_all()` 真覆盖 docstring 5 条规则中的第 2 条（非 ST / 非停牌 / 非退市风险）；
- `risk_check_1` 的 `delisting_list` 透传从"死参数"变为有效输入，退市股在
  分析前即 HARD_VETO 早停，不会进入 Round 1；
- 消除了 ADR-0012 §6 同款的测试盲区：新回归测试真实走 `delisting_list` 路径。

### 负面 / 风险

- 行为变更面：所有 `check_all()` 调用方（`risk_check_1/2/3`、System Agent overlay）
  现在会消费 `delisting_list`。任何下游如果传了非空 `delisting_list`，之前 PASS
  的标的现在会 HARD_VETO —— 这是**预期修复**，但需在发布说明中显式标注。
  `risk_check_2/3` 当前不传该参数（默认 None），不受影响。

### 回滚方案

- revert 本次 `feat(risk)` commit 即可完全回滚（单点改动，不影响 ST / 停牌 /
  涨跌停 / 流动性 / 冲击成本 / 仓位任何既有逻辑）；
- 测试回滚同理：revert `test(risk)` commit 恢复旧测试（不推荐保留，仅作为
  回滚路径存在）。

## 4. 守约验证

- §3.1 硬风控不可覆盖：修复落在 `check_all()` 代码层（确定性 list membership），
  不给 LLM 任何覆盖机会；HARD_VETO 判定不可被软风控推翻。
- §3.1 单一事实源：`hard_risk.py` 仍是唯一硬风控判定点，未新增第二份逻辑。
- R5 metrics：新检查走 `check_all()` 既有 `_record()` 路径，无双重计数。
- 工具白名单：不新增工具调用，无 registry 变更。

## 5. 测试覆盖

| Case | 文件 | 验证点 |
|------|------|--------|
| `test_check_all_delisting_list_triggers_hard_veto` | `tests/test_risk.py` | `check_all(code, delisting_list=[code])` → HARD_VETO + reasons 含"退市" |
| `test_delisting_risk_via_delisting_list_hard_veto` | `tests/test_risk_nodes.py` | `risk_check_1` state 走真实 `delisting_list` → HARD_VETO（替代旧假阳性） |

## 6. 变更清单

- `src/advanced_trading_agent/risk/hard_risk.py` — `check_all()` checks 列表加
  `("退市风险检查", lambda: self.check_delisting_risk(code, delisting_list))`
  （`check_suspension` 之后）
- `tests/test_risk.py` — 新增 `test_check_all_delisting_list_triggers_hard_veto`
- `tests/test_risk_nodes.py` — 删除旧 `test_delisting_stock_hard_veto`（假阳性）；
  新增 `test_delisting_risk_via_delisting_list_hard_veto`
- `docs/ADR/0020-risk-delisting-check-all-wiring.md` — 本文件
