# 圆桌报告结构改进 + UI 重复渲染修复（prompt 级开源对照）

**日期**：2026-08-10
**范围**：圆桌 4 worker + Moderator 的报告 prompt 结构；verdict 卡 / full_report 前端渲染；对应测试。
**触发**：用户反馈三点 —— ① 子 agent 与主 agent 的聊天记录质量可改进；② 报告要先给结论、中间是分析与推荐原因、数据不足放最后、去掉"仿 TradingAgents"字样；③ UI 总结报告卡片下方重复渲染了一段。

---

## 一、聊天记录质量分析（2026-08-10 医疗服务 & 养殖业 圆桌）

| # | 问题 | 证据 | 根因 |
|---|------|------|------|
| 1 | **数字/单位错误** | Risk 报告写「516670.SH 否决（成交额0.25亿 < 500万元）」— 0.25亿=2500万元，算术不成立；且硬风控真实阈值是日成交额 ≥ 1000万（`risk/hard_risk.py` rule 3），"500万"是自创阈值 | prompt 未注入硬风控阈值原文 + 无数字自检规则 |
| 2 | **证据表缺失** | 4 个 agent 的 Round 1 报告都没输出 | 判断项 | 结论 | 关键证据 | 解读 | 对立场影响 | 表格，直接写小标题段落 | 模板要求"第一行结论+证据表"但 LLM 优先响应后面小节标题 |
| 3 | **编造规则引用** | Analysis Round 2 引用「ADR-0022 工作范式第6条」「兜底+1规则」— 这些在 skill 中不存在 | 无"只引用实际存在的规则"约束 |
| 4 | **数据口径噪音** | 4 个 agent 每轮都写「无重大口径冲突」 | 模板让"无问题写『无重大口径冲突』"→ 实际总是写 |
| 5 | **事件空心化时硬圈板块** | Event 报告写「盘面领涨但无新闻支撑」，却仍输出「事件驱动板块: 养殖业、创新医疗服务」 | 模板强制"事件驱动结论必须给出"，无"无事件驱动板块"出口 |
| 6 | **UI 重复** | 报告总结卡（含「Moderator 推理」全文）下方又渲染一遍同样的 full_report | `_frontend_verdict_card.reasoning` = 完整 verdict 文本 + `renderFinalReply` 追加 `full_report` 文章，双重重复 |

### Event 与 Market 板块重合的机制解释（用户追问）

Event worker 的注入视图（`market_hotspot._build_agents`）只包含：
- `common_head`（用户问题/交易日/当前日期）
- `Top 板块名称: {sector_names}` — **Market 扫描出的 Top 5 板块名**
- `_build_event_tier2_context` — 按 focus_sector / Top 板块过滤的新闻块

即 Event 是"候选池上的事件评估者"，不是"从新闻独立发现板块者"；候选池共享是架构设计，不是 bug。真实改进点 = 无新闻支撑时输出「无事件驱动板块」而不是在池内硬圈（已落地，见 §三）。

---

## 二、开源参考 prompt 对照（核心源码抓取验证，非 README）

### 2.1 TradingAgents（TauricResearch，96k★）— market_analyst.py / news_analyst.py / aggressive_debator.py

| 机制 | 原文（源码） | 本项目落地 |
|------|-------------|-----------|
| 工具参数精确契约 | "use the exact name of the indicators provided above as they are defined parameters, otherwise your call will fail" | 已有 `tool_workflow` 白名单 + 参数示例（ADR-0027） |
| 数据源 truth 层级 | "call get_verified_market_snapshot … treat it as the source of truth … If another tool's output conflicts with the verified snapshot, flag the discrepancy rather than inventing a reconciled number" | 已有「注入 context 优先 + 冲突标注」语义 |
| 禁造历史验证 | "Do not claim historical validation, support/resistance bounces, or exact percentage moves unless they are directly supported by tool output with concrete dates and prices" | 已有「禁止编造数据源字段名/时间戳」 |
| 报告末尾强制表格 | "Make sure to append a Markdown table at the end of the report to organize key points" | 本项目的证据表在**中间**（结论先行 → 分析表），与 TradingAgents 相反 —— 用户明确要求结论先行，故不照搬 |
| PM 终裁锚定 | "Rating Scale (use exactly one)" / "Be decisive and ground every conclusion in specific evidence" | Moderator 已有 RECOMMEND/WATCH/REJECT 三选一 |

### 2.2 ai-hedge-fund（virattt，62k★）— llm_agent.py / buffett.py

| 机制 | 原文（源码） | 本项目落地 |
|------|-------------|-----------|
| 失败合同：数据错误 fail loud、LLM 失败 abstain（非 neutral） | "Data-layer errors PROPAGATE (fail loud — a broken snapshot must never silently become a neutral view). LLM call/parse failures ABSTAIN" | 本项目 Moderator JSON 缺失 → `RoundtableRunError(moderator_json_missing)` fail-fast，等价语义 |
| 置信度锚定刻度 | "Confidence scale (0-100): 90-100 exceptional conviction with strong evidence; 70-89 solid conviction; 40-69 mixed; 10-39 weak or speculative" | 评分 0-10 已有，但无锚定描述（未落地，后续可加） |
| 信号规则与条件绑定 | "bullish: a strong, durable business at a reasonable or better price. bearish: … neutral: mixed evidence" | 各 skill boundary_rules 已是条件式 |
| 只基于注入数据 | "Reason ONLY from the data provided … Do not invent numbers. If the data is insufficient to judge, say so and go neutral" | 已有「数据不足必须明说」 |

### 2.3 对照结论

两个代表项目都没有"结论先行 → 中间分析 → 最后数据不足"的结构 —— 那是**用户侧 UX 偏好**，本项目按用户要求定制；开源项目贡献的是**数字纪律 / 阈值注入 / 失败合同 / 禁造验证**四类机制，已全部落入本轮改动。

---

## 三、本轮改动清单

### 3.1 Prompt 结构（roundtable/skills/*.py + roundtable_engine.py）

统一报告结构（4 角色 report_template）：
```
第一行结论（**立场/score** 加粗）
→ 证据表（| 判断项 | 结论 | 关键证据 | 解读 | 对立场影响 |）
→ 触发条件（升级/降级阈值）
→ 推荐 / 事件驱动结论 / 风控结论（含推荐原因）
→ 数据不足（放最后，仅在影响结论时写 1-2 句；无问题不写本段）
```

- `market` 1.12.0 → **1.13.0**；`analysis` 1.13.0 → **1.14.0**；`event` 1.15.0 → **1.16.0**；`risk` 1.15.0 → **1.16.0**；`moderator` 2.0.0 → **2.1.0**（AGENTS.md §3.3 改 prompt 必升版本）
- 去掉所有「(仿 TradingAgents, 必须给出)」字样 → 「（结论，必须给出）」
- Risk 新增 boundary_rules 9-10：**硬风控阈值原文**（日成交额 < 1000万 → veto，流动性 < 5亿 → downgrade，禁止自创阈值）+ **数字自检**（单位换算、禁止 '0.25亿 < 500万元' 式矛盾）
- Analysis 新增 boundary_rules 9-10：引用 ADR/公式必须是本 prompt 实际存在的 + 数字自检
- Event 新增 boundary_rules 9-10：**无事件支撑不得硬圈板块**（输出『无事件驱动板块（候选池内新闻支撑不足）』）+ 禁止自创规则/证据 ID
- `_OUTPUT_FORMAT_STYLE` 追加 9-11 通用规则：数据口径省略 / 数字自检 / 禁止自创规则引用

### 3.2 UI 重复渲染修复

- **根因**：`_frontend_verdict_card.reasoning` = 完整 verdict 文本（含「# 市场热点 + ETF 推荐」「## Auditor 总结」全文）→ 在「Moderator 推理」callout 整段重复；`renderFinalReply` 又在卡片下方追加同样的 `full_report` 文章。
- **console.py**：新增 `_extract_verdict_reasoning()` — 按「**理由** 行 → **最终决策** 行 → 板块圆桌裁定 标题 → 截断 120 字符」提取一句理由；完整报告仍走 `full_report`。
- **timeline.js**：`full_report` 折叠为 `<details class="full-report-wrap">`（默认收起，summary「查看完整报告」），并剥离 Moderator 终裁 ```json``` 契约块（机读通道不进人类可读报告）。
- **app-refined.css**：新增 `.full-report-wrap` / summary 样式。

### 3.3 测试

- `test_roundtable_skills.py`：4 角色 version 期望 + Moderator 2.1.0
- `test_console_js_modules.py`：`test_render_final_reply_full_report` 更新为 details 折叠 + JSON 剥离断言
- `test_frontend_event_adapter.py`：新增 `_extract_verdict_reasoning` 3 个单测

### 3.4 验证

- `pytest tests/test_roundtable_skills.py tests/test_console_js_modules.py tests/test_frontend_event_adapter.py tests/test_roundtable_verdict.py` → **142 passed**（轻量子集，未跑 console_web / langgraph 慢速 e2e）
- `ruff check` 全绿

---

## 四、后续可做（未落地）

1. **置信度锚定描述**（ai-hedge-fund 式）：各 agent 评分 0-10 加锚定语义（如 ≥7 强证据 / 5-6 混合 / ≤4 弱证据）
2. **Event 独立板块发现通道**：若产品需要 Event 从新闻独立发现板块，需在 `event_view` 注入**未过滤的全量新闻摘要** + 允许输出候选池外板块（当前是评估者定位，不开启）
3. **Reasoning 审计输入**：「挑刺」按钮取 `.verdict-callout` 文本，reasoning 变短后审计上下文变少 —— 可改为取 `.full-report-wrap` 展开内容

---

# 第二轮：结论段显式化（2026-08-10 用户复测反馈）

用户复测新一轮圆桌记录（医疗服务 & 养殖业），结论：**发言结构仍不清楚——4 个 agent 全部跳过第一行结论，直接从小节开始**；且暴露 3 类新的幻觉。

## 二轮问题与修复

| # | 问题（证据） | 修复 |
|---|-------------|------|
| 1 | **第一行结论丢失**：模板要求 `**立场: ...**` 第一行，但 4 agent 输出全部以「触发条件/风控触发条件/证伪与触发条件」开头 —— 用户感知“第一步没结论” | 报告结构改为显式小节：**`## 结论`（第一段必须是结论，禁止数据不足/触发条件开头）→ `## 分析`(证据表) → `## 推荐` → `## 触发条件` → `## 数据不足`（最后）**；`_OUTPUT_FORMAT_STYLE` 规则 1-2 强化 + 小节顺序固定 |
| 2 | **Risk 首轮仍误标 veto**：正文写「2500万 > 1000万，不满足 veto」但结论栏标 veto（Round 2 才修正为 downgrade） | 阈值判断与结论标注一致性依赖数字自检（已有）+ Moderator 追问（已有），继续观察 |
| 3 | **编造条款编号**：Moderator 问「ADR-0027 第1条 or 第9条」、Risk 答「ADR-0027第1条」—— ADR-0027 是工具核实规范，无条款编号；条号是 LLM 基于真实编号的臆造 | Risk boundary_rules 9 明确「描述硬边界只用阈值数字，不附加条款编号」；Moderator question_template 加规则 6「只问阈值数字，不诱导条款编号」 |
| 4 | **Analysis 编造拥挤度区间**：「涨停92只∈[80,120)」—— 区间在注入 context 中不存在 | Analysis boundary_rules 11：「拥挤度分级阈值必须来自注入 context，禁止自创区间」 |
| 5 | **verdict 卡 contradictions 垃圾文本**：「WATCH 与 首板82家 数据矛盾」「但零涨停 与 ev 数据矛盾」—— 后端正则 fallback 贪婪误提取 | `_fallback_extract_contradictions` 加 `_junk_pair` 过滤：立场词/连接词开头、纯数字/过短配对 |

## 二轮版本

market 1.14 / analysis 1.15 / event 1.17 / risk 1.17 / moderator 2.2。验证：145 passed（skills + js modules + frontend adapter + verdict 轻量子集）。

## 二轮正确性评估（用户问“分析得是否正确”）

✅ **进步（相对首轮）**：数字自检生效（2500万 > 1000万 判断正确，非首轮“0.25亿<500万”）；数据不足段置后；无“仿 TradingAgents”字样；Event 无新闻支撑给优先级排序不硬圈；Moderator 抓到 Risk 自相矛盾并让其在 Round 2 修正 —— 圆桌自纠机制有效；证据 ID 引用规范。

❌ **问题**：见上表 1-5。其中 1（结论丢失）是结构问题，2-5 是幻觉/渲染问题。
