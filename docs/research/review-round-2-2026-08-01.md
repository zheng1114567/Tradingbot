# 评审：圆桌 4 席 + P0-1/2/3/4 + NEUTRAL 提案

> **VERDICT: NEEDS-REVISION**
> 一句话：成本和 4 席解了，但「只用免费档 Tushare」和 P0-1 industry_quality **直接冲突**——`index_classify` / `fina_indicator` / `fund_basic` 全是 2000 积分档，免费档（200 积分）拿不到；外加 contradiction_detector 的 8 个 pattern 全部围绕 Market/Event/Analysis/Backtest，新方案 4 席（hot_money/policy/unlock/risk）下**全部失效**需要重写。

---

## 0. 吃透（事实校验）

| 现状 | 来源 |
|---|---|
| 圆桌 4 席 = market/event/analysis/risk（`etf_watchlist_autogen.py:307`） | 实读 |
| specs.py 已有 12 key（market/event/analysis/backtest/risk/hot_money/policy/unlock/system/memory/report/approval） | 实读 |
| `hot_money` 完整实现；`policy` / `unlock` **placeholder**（`a_share_signals.py`）；`multifactor` **完整实现**（不是 placeholder，per 你上轮 G5 描述需修正） | 实读 |
| `check_etf_execution` 已存在，溢折价>2% 是 **SOFT_VETO**（不是 HARD_VETO，`hard_risk.py:193-198`） | 实读 |
| `SystemDecision.decision ∈ {RECOMMEND, WATCH, REJECT}` 3 态（`agents/schemas.py:171`） | 实读 |
| `contradiction_detector` 8 个 pattern 全部围绕 Market/Event/Analysis/Backtest/Memory（`roundtable/contradiction_detector.py:33-82`） | 实读 |
| `_apply_hard_veto_override` / `_apply_soft_veto_override` **已在 system_agent 实现**（`agents/system_agent.py`）；rubric_thresholds 已有 `recommend_min_total=9, watch_below_total=9, reject_on_risk_score=0` | 实读 |
| `agent_evidence / agent_tool_calls / agent_self_checks` 是 `Annotated[dict, operator.or_]`（`graph/state.py:81-83`），新增 Agent key 写嵌套 dict 不破 LangGraph 兼容 | 实读 |
| `graph/workflow.py` 圆桌走 `_build_single_ticker_roundtable` + `sa_round2_judge`；`pre_moderator` 在代码里**完全不存在**（ADR-0008 提案是纯新加） | 实读 |
| LLM 默认 `qwen-flash`；qwen-turbo 2026-04 价 ¥0.3/M input + ¥0.6/M output（用作 qwen-flash 保守估算） | 实读 + web |

---

## 1. G1~G4 重审

### G1: 圆桌 4 席 + 加权 = 真解
- **解了**：4 席不扩 = 解决 10 席版"为凑数硬拆"问题
- **新风险**：weight 1.0/1.5/1.5/1.5 在 4 席下区分度尚可
- 算：3 看多 × 1.0+1.5+1.5 × 1.0 confidence = 4.0，1 看空 1.5 × 0.5 = 0.75 → 加权 +3.25/5.5 = +0.59 > +0.20 阈值 → **RECOMMEND**。单 risk 软 veto 1.5 压不过 3 看多 **是设计意图**：软层管软分歧，硬底线走 `check_etf_execution`（已存在）
- **但**：4 席下 hot_money=1.0（最低）和 risk=1.5 的差距在 4 票里会被 confidence 放大，**真正可控**。G1 解了

### G2: 免费档 Tushare = **没解，且更严重** ⚠️
**致命发现**：Tushare 免费档 = **200 积分**（注册即送），不是 ADR-0005 写的 "100 积分"

| 接口 | 积分 | 免费档 |
|---|---|---|
| `stock_basic` | 0 | ✓ |
| `daily`（个股 1年） | 200 | ✓ 但**只能查 1 年** |
| `fund_basic`（ETF 列表） | 2000 | ❌ |
| `fund_daily`（ETF 日线） | 2000 | ❌ |
| `fina_indicator`（财务指标） | 2000 | ❌ |
| `index_basic` | 2000 | ❌ |
| `index_classify`（申万） | 2000 | ❌ |
| `index_member_all`（申万成分） | 2000 | ❌ |
| `index_daily`（行业日线） | 2000 | ❌ |
| `fund_adj`（基金复权因子） | 5000 | ❌ |

**结论**：
- P0-1 industry_quality 需要的 `index_classify` + `index_member` + `fina_indicator` **全 2000 积分，免费档拿不到**
- P0-2 etf_microstructure 需要的 `fund_basic` + `fund_daily` **也 2000 积分**
- **5 年 PE 分位历史 akshare 拿不到**（一般 1-2 年）
- 替代：akshare `sw_index_third_info`（只有二级）+ `stock_board_industry_cons_em`（深度有限）+ `fund_etf_fund_info_em`（有 ETF 但没财务）
- **G2 升级为 OPEN QUESTION**：要么承认要 Tushare 2000 积分档（~¥200 个人版），要么 P0-1/P0-2 全走 akshare/eastmoney 降级（**5 年分位改 1-2 年分位**）

### G3: Token 成本/延迟 = 部分解
**单 Agent 单次发言估算**：input 2500 token（system prompt + 候选摘要 + 上下文）+ output 1000 token = 3500 token

| 场景 | 计算 | tokens/scan | 成本/scan (¥0.5/M in + ¥1.0/M out) | 月度成本 (22日) |
|---|---|---|---|---|
| 现状 4 席 max_turns=20 | 5 Agent × 20 turns × 3500 | 350,000 | ¥0.18 | **¥3.9** |
| 新增 Round 1 加 2 Agent | 2 × 3500 | 7,000 | ¥0.0045 | **¥0.10** |
| 新方案 Round 1 6 Agent × 1 | 6 × 3500 | 21,000 | — | — |
| 新方案 Round 2 4 席 × 3 轮 + moderator | 13 × 3500 | 45,500 | — | — |
| 新方案 Round 1 context 进 Round 2 prompt（每轮 +5K input × 4 席 × 3 轮） | +60,000 | 60,000 | — | — |
| **新方案总** | | **126,500** | **¥0.085** | **¥1.9** |

- G3 **真解**：新增 2 Agent 成本 ¥0.10/月（可忽略），整体**反而省 51%**（350k → 126k）
- **真问题**：Round 1 输出进 Round 2 prompt 的 context 累积（4-5K / 席 / 轮 × 4 席 × 3 轮 = 60K 增量 = **整体 token 翻倍**）
- **应对**：在 Round 2 prompt 里**只塞 top 3 evidence ID + stance**，不塞完整 reasoning（vote_aggregator 已经在做了）
- **延迟**：90s/scan（vs 现状 ~30s）— 但**有 termination_reason 收敛早停**，3 轮是上限

### G4: golden fixture = 没解
- 现状 `tests/` 目录**完全没有** `fixture*` / `golden*` 文件
- ADR-0008/0009 没提 fixture 设计
- **新方案 4 个 fixture case 必须新建**（见 §5）

---

## 2. 新方案 5 个担心的真答案

| # | 担心 | 真答案 |
|---|---|---|
| 1 | state schema 怎么扩 | **不破**：新 Agent 的 evidence 写 `agent_evidence["industry_quality"] = [...]`（嵌套 dict，Annotated[dict, operator.or_] 已支持）；行业报告存 `tier2_data["industry_quality"]` 和 `tier2_data["etf_microstructure"]`（与 `tier2_data["a_share_signals"]` 同级）。**真坑**：`graph/workflow.py` 需要新加 LangGraph 节点（`pre_roundtable_evidence` + `industry_quality_node` + `etf_microstructure_node`）— 这是新代码路径，要新写 |
| 2 | risk 软 veto 1.5 压不过 3 看多 4.0 | **设计意图**：算过 +3.25/5.5 = +0.59 → RECOMMEND。reasoning 必须**显式说** "risk 软 veto 已记录但未压倒"；真硬底线走 `check_etf_execution`（已存在）。**额外补丁**：新增 ROUNDTABLE_RULE 17 — "soft veto 单席无法压倒 ≥3 票看多时，reasoning 必须 verbatim 列出该 veto 原因" |
| 3 | industry_quality 跟 market 边界 | **不冲突但 spec 必须写明**：market 看横向时间序列（板块过去 N 天动量 / 资金流），industry_quality 看横截面（行业 ROE / PE 分位）。specs.py 两个 Agent 的 `role_contract` 各加一句"我不做 X" |
| 4 | 申万主 + 中证辅 mapping | **真坑**。建议：写 `data_agent/industry_mapping.py` 静态字典（10 个申万一级 ↔ ~30 个中证一级），加 `mapping_error` data_status 字段，**mapping 缺失 → industry_quality.data_status=insufficient → 强制 NEUTRAL**（与 ADR-0011 联动） |
| 5 | NEUTRAL 加枚举对 memory_agent 影响 | **需要重做归因桶**。建议：memory_agent 在 NEUTRAL 时**只记 event 不归因**（不更新 hit rate），理由 = NEUTRAL 是"没数据"不是"信号"，归因无意义。specs.py `memory_agent.output_contract` 加 `if decision==NEUTRAL: skip signal_attribution` |

---

## 3. 免费档 Tushare 4 接口 + 5年 PE 历史能力

| 项 | 状态 | 替代方案 |
|---|---|---|
| `index_classify` | ❌ 2000 积分 | akshare `sw_index_third_info`（只到二级）+ 静态 `industry_mapping.py` |
| `index_member` | ❌ 2000 积分 | akshare `stock_board_industry_cons_em`（深度有限，需本地缓存） |
| `fina_indicator` | ❌ 2000 积分 | baostock `query_finance_basic_info` + 东方财富爬虫（项目已有，但字段不标准） |
| `index_daily` | ❌ 2000 积分 | akshare `stock_industry_index_em`（**只有 ~2 年历史**） |
| **5 年 PE 分位** | ❌ **做不了** | **降级为 1-2 年分位**（akshare 限制） |
| 跟踪误差 30 天 | ✓ 自算 | `√(Var(r_etf - r_benchmark))` 直接在 etf_microstructure 实现 |
| ETF 规模 | ✓ akshare | `fund_etf_fund_info_em` |
| 申万 5 年 PB 分位 | ❌ **做不了** | 同 PE，1-2 年 |

**新方案落地的最低数据预算**：Tushare **0 积分**（不接免费档） + akshare + 东方财富 + baostock 兜底链。**5 年分位降级为 1-2 年**（spec 必须写明）

---

## 4. 5 年分位降级 + 实施成本

W1：P0-3+P0-4 + fixture 骨架 + **数据降级接口**（akshare/东财/baostock）
W2：industry_quality + etf_microstructure 实现 + Round 1 接入 + **申万 mapping 静态表**
W3：圆桌实测 + e2e + NEUTRAL 落地
W4+：校准 + memory

**新增成本**：industry_quality 实现 ~300 行 + etf_microstructure ~250 行 + 申万 mapping 静态表 ~100 行 + Round 1 接入 LangGraph 节点 ~200 行 + vote_aggregator ~200 行 + 4 fixture ~400 行 = **~1450 行**（W1-W3 总）

---

## 5. 4 fixture case 具体设计

| # | 名称 | 输入 mock | 期望 SystemDecision |
|---|---|---|---|
| 1 | `fixture_hard_veto_halt.json` | `check_etf_execution(is_suspended=True)` → HARD_VETO；industry_quality / etf_microstructure OK；3 Agent 升级 | `decision=REJECT, position=0, risk_verdict=HARD_VETO, termination_reason="risk_veto"`, reasoning 含 "ETF 停牌中" |
| 2 | `fixture_consensus_boundary.json` | 4 席里 hot_money=upgrade(conf=1.0), policy=upgrade(0.8), unlock=upgrade(0.6), risk=neutral(0.5) | `consensus_pct=0.75`, `weighted_score=+0.6×1.0 + 0.6×1.5 + 0.6×1.5 + 0×1.5 = +2.7`, `decision=RECOMMEND`（前提 tier1 risk pass） |
| 3 | `fixture_neutral_insufficient.json` | industry_quality.data_status=insufficient（mapping 缺失），etf_microstructure.data_status=insufficient, 其他 4 Agent NEUTRAL | `decision=NEUTRAL`（强制），`position=0`, `reasoning="行业分类 mapping 缺失, 5 年分位无法计算"`, `memory_signal_attribution_skipped=True` |
| 4 | `fixture_historical_replay_2026-06-01.json` | 复现 2026-06-01 真实 snapshot（含 tier1 + tier2 + 圆桌 4 票 + moderator 原始输出） | 跑新 system 后 `decision` / `position` / `alpha_source` / `risk_verdict` 与历史一致；reasoning 关键词集合匹配度 ≥ 80% |

**fixture 框架建议**：JSON 输入 + JSON 期望输出 + `pytest-regression` 标记 (`@pytest.mark.regression`)，CI 必跑

---

## 6. REVISED PLAN

1. **承认数据降级**：P0-1 行业 5 年分位 → 1-2 年分位（spec 写明）；P0-2 ETF 元数据走 akshare 兜底（已存在）；Tushare 免费档不接 P0-1/P0-2（**取消 ADR-0005 隐含假设**）
2. **复用 system_agent 现有机制**：`pre_moderator_veto` 不新加节点，复用 `_apply_hard_veto_override` + `_apply_soft_veto_override`（`agents/system_agent.py:527-602`），只在 pre-roundtable 步骤**多跑一次 `check_etf_execution` 触发短路**（与 ADR-0008 §5 等价但代码改动小）
3. **加 ROUNDTABLE_RULES 17-20**（V3 补丁）：17) soft veto 单席压不过 3 看多时 reasoning 必列原因；18) data_status=insufficient 触发 NEUTRAL 强制；19) MIN_CONSENSUS 计算排除 NEUTRAL Agent；20) NEUTRAL 不入归因桶
4. **新建 vote_aggregator.py**（ADR-0009 提案保留），4 席内加权，risk 软 veto 必入 top_contributors
5. **新建 fixture 框架**：4 个 case（W3 前写完），CI 必跑
6. **重写 contradiction_detector**：8 pattern 改为适配 hot_money/policy/unlock/risk 4 席（如 hot_money 高温 + policy 利好 = "ct_hotmoney_policy"，policy 利好 + unlock 大额解禁 = "ct_policy_unlock"）
7. **NEUTRAL 加枚举**（ADR-0011）：与 RECOMMEND/WATCH/REJECT 并列，rank = WATCH < NEUTRAL < RECOMMEND（理由：NEUTRAL 是"没数据"在 WATCH 之上，因为 WATCH 至少有数据）
8. **降级 rubric_floor**：rubric_thresholds 新增 `neutral_floor=0`（data 不足时 floor=NEUTRAL）

---

## 7. ADR 修订概要（详见 diff 文件）

| ADR | 关键 v2 改动 |
|---|---|
| **0008** | §决策 4 FORCE_WATCH_ON_DIVERGENCE 改"任何 Agent 报 extreme ∧ 圆桌总权重反向"；§决策 5 pre_moderator_veto 改"复用 system_agent 现有 hard/soft 机制"；§决策 6 加规则 17-20（V3） |
| **0009** | §量化指标 总权重 17.5 → 5.5；默认权重改 4 席；§决策 1 通过阈值 +3.5 → +1.1（标准化 ±0.20 × 5.5 = ±1.1） |
| **0011 新** | SystemDecision 加 NEUTRAL 枚举；触发条件；rank 顺序；归因跳过；影响范围（schema / report / pipeline / console.js） |

---

## 8. OPEN QUESTIONS（要 owner 拍板）

1. **Tushare 付费问题**（P0-1/P0-2 生死）：接受降级到 akshare（1-2 年分位） / 还是开 2000 积分档（~¥200）？
2. **5 年分位 vs 1-2 年分位**：industry_quality 5 年是核心卖点还是装饰？降级后估值分位的统计意义还成立吗？
3. **NEUTRAL 与 WATCH 排序**：rank WATCH < NEUTRAL < RECOMMEND（推荐）还是 WATCH = NEUTRAL 合并（更省事）？
4. **pre_moderator 节点 vs 复用 system_agent**：新加 LangGraph 节点（结构清晰） vs 复用现有机制（改动小）？
5. **申万 mapping 缺失的容错**：mapping 错了 → NEUTRAL（保守）还是 WATCH + warning（让圆桌自己决）？

---

## 9. 风险清单（与现状冲突）

- **R1**：`contradiction_detector` 8 pattern 全部失效，必须重写（W2 工作量）
- **R2**：`a_share_signals.py` policy / unlock 是 placeholder，**Round 1 接入这 2 个 Agent 输出的 stance 永远是 neutral**（设计如此，但要让用户看到）
- **R3**：现有 `sa_round2_judge` 节点判断进 Round 2 的逻辑**要改**（现状以"是否需要辩论"为条件，新方案是"是否所有 Round 1 evidence 就绪"）
- **R4**：`console.js` 4 席显示逻辑（`round-seat-state`）要改（market/event/analysis/risk → hot_money/policy/unlock/risk）— Web UI 也要更新
- **R5**：`FinalReport` 渲染（`report_agent.py`）要支持 NEUTRAL 枚举，否则 4 态决策渲染失败

---

## 10. 总结

**G1 ✓ / G2 ✗（致命冲突） / G3 ✓（部分） / G4 ✗（需新建 fixture）**

P0-1/P0-2 与免费档 Tushare **硬冲突**，需要 owner 拍板数据降级还是付费。P0-3/P0-4 设计合理，但要重写 contradiction_detector + 新建 fixture 框架。NEUTRAL 枚举建议加，与 ADR-0011 同步落。**最大风险是工作量的低估**：现状假设 Round 1 6 Agent 是「前序证据」已经存在，实际 market/event/analysis/backtest 是 round 1 化的复用，industry_quality/etf_microstructure 是全新；fixture 框架 + contradiction_detector 重写 + console.js UI 更新都是**没计入 W1**的隐藏成本。
