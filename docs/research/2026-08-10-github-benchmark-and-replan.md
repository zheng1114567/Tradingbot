# 钱盾·圆桌：GitHub 开源项目对标与方案审计报告

**日期**：2026-08-10  
**范围**：当前工作树（含未提交改动）的数据层、Agent/Prompt/Skill/Tool、Memory、报告/SSE/Markdown；GitHub 代表项目核心源码。  
**方法**：项目文档与源码交叉核验；GitHub API 元数据核验；重点项目读取 graph/orchestrator、tool、memory、data、schema/render 源码。Star/更新时间仅作活跃度参考，不作为质量结论。

## 一、结论摘要

项目不需要更换 LangGraph，也不需要照搬 TradingAgents 的 11 Agent 或 FinRobot 的 AutoGen GroupChat。现有“确定性数据准备 → Supervisor → 4 worker 双轮讨论 → Moderator 结构化裁定 → 硬风控不可覆盖”的主线是正确的，并且在工具白名单、A 股硬风控、数据视图隔离、SSE 体验方面优于多数开源 demo。

真正的问题不是“Agent 不够多”，而是四个闭环尚未完全闭合：

1. **数据时间与来源闭环**：设计要求 `event_time/available_at/ingested_at`，生产数据流尚未系统执行 PIT；部分缓存的业务名称和真实数据语义不一致（最典型是 `northbound_top10` 实际落了龙虎榜 proxy）。
2. **Memory 学习闭环**：代码能写 JSONL、召回近期记录和生成摘要，但设计中“pending 决策 → 1/3/5/10 日 outcome → 超额收益 → reflection → 下次召回”的核心链路没有实现。
3. **Agent 契约闭环**：生产 prompt 在 `roundtable/skills/*.py`，规范在 `agents/specs.py`，两套版本号不一致；文档称 11/17 Agent，而实际注册表为 8 个 key。规范、运行时和文档尚未形成单一事实源。
4. **报告可读性闭环**：后端已有结构化 verdict + 完整 Markdown，前端自研渲染器安全但功能有限；证据 ID、结论、反对意见、失效条件、数据新鲜度还没有形成稳定的“研究报告信息架构”。

**2026-08-10 本轮修正**：对标结论保持不变——主架构方向正确，不回迁 AutoGen、不增加 Agent；已落地修复的是契约漂移：当前文档与用户可见标签统一为 LangGraph supervisor，`collect_round1/force_neutral` 成为显式 NEUTRAL 门禁描述，Moderator 终裁 JSON 缺失/非法统一 fail-fast 为 `RoundtableRunError(error_code="moderator_json_missing")`，不再从散文提取 WATCH 或用候选池补造推荐。

**总体判断**：架构方向 8/10；数据工程 6/10；Agent 工程 7/10；Memory 4/10；报告可读性 6/10；可审计性 6/10。当前最值得投入的是数据语义/PIT、Memory outcome 闭环和契约统一，而不是继续增加 Agent。

---

## 二、代表项目与可借鉴机制

### 1. 多智能体/量化

| 项目 | 路线与定位 | 核心机制 | 对本项目的价值 |
|---|---|---|---|
| [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents) | LangGraph 多 Agent，论文+生产级 demo；Apache-2.0；96,852★；2026-07-18 push | 动态 analyst 图；Bull/Bear 与三方 risk debate；Pydantic 终裁；pending memory 在后续运行结算 outcome；图结构签名进入 checkpoint | 借 deferred reflection、pending 永保的 rotation、结构化 schema→Markdown renderer、checkpoint graph signature；不照搬 11 Agent |
| [virattt/ai-hedge-fund](https://github.com/virattt/ai-hedge-fund) | 显式 pipeline 的多策略基金；MIT；62,744★；2026-08-07 push | `Signal(value∈[-1,1])`；观点与仓位分离；`abstained` 与真实 neutral 分离；同输入 `CycleRecord` 可复现；risk 只减仓不重新分配；prompt+response 缓存兼审计 | 最值得借鉴：失败合同、abstain/neutral 区分、观点→组合→风险→执行分层、完整周期记录 |
| [AI4Finance-Foundation/FinRobot](https://github.com/AI4Finance-Foundation/FinRobot) | AutoGen GroupChat/Leader，教学与研究报告工作流；Apache-2.0；7,756★ | Agent library（职责/profile/toolkit）；Leader nested chats；新 equity 分支用字段映射生成报告段落 | 可借鉴固定 `field_mapping` 的报告生成；不建议回迁 AutoGen 或字符串 `TERMINATE` |
| [microsoft/qlib](https://github.com/microsoft/qlib) | 量化数据/实验/回测基础设施，不是 Agent 框架；MIT；47,215★ | DataHandler raw/infer/learn 数据键；Recorder 记录对象与实验 | 借鉴统一数据访问接口和实验 recorder；不引入整套 qlib 重构当前 6 阶段流水线 |

关键源码：
- TradingAgents：`tradingagents/graph/trading_graph.py`、`graph/setup.py`、`agents/utils/memory.py`、`agents/utils/structured.py`、`agents/schemas.py`。
- ai-hedge-fund：`hedge_fund/pipeline/run_cycle.py`、`signals/llm_agent.py`、`portfolio/construction.py`、`risk/limits.py`、`llm/cache.py`。
- FinRobot：`finrobot/agents/workflow.py`、`agent_library.py`、`finrobot_equity/.../agent_manager.py`。
- qlib：`qlib/data/dataset/handler.py`、`qlib/workflow/__init__.py`。

### 2. 数据与爬虫

| 项目 | 优点 | 限制/风险 | 结论 |
|---|---|---|---|
| [akfamily/akshare](https://github.com/akfamily/akshare) | A 股/ETF/公告/新闻/日历覆盖广，更新活跃；MIT；21,902★ | 多接口仍是东财/新浪网页适配，无统一 schema/PIT；AKShare 与项目直连东财可能是同源故障 | 继续作为覆盖面适配层，但不能把它当独立冗余源；必须经过本项目 contract/provenance |
| [waditu/tushare](https://github.com/waditu/tushare) | Pro 数据字段较稳定，财务/复权/日历有价值；BSD-3 | GitHub 客户端长期不活跃；积分门槛；仓库 `pro_bar` 重试实现不能直接依赖；token/服务合规需确认 | 作为可选付费 tier，优先补财务、复权因子、交易日历，不作为免费默认必需项 |
| [mootdx/mootdx](https://github.com/mootdx/mootdx) | 通达信 TCP，规避 HTTP 同源故障；内置 retry/cache；MIT | 2024-07 后无更新；长历史需分页；服务稳定性无保证 | 保留为日线独立兜底，不扩展为核心实时源 |
| [QuantConnect/Lean](https://github.com/QuantConnect/Lean) | provider/cache 分层、token bucket、factor/map file、normalization mode、交易日历设计成熟 | C# 重型引擎，A 股日历需自定义 | 借接口思想：来源/缓存分层、企业行动因子、证券代码历史映射；不引入运行时 |

### 3. Markdown/报告渲染

| 项目 | 机制 | 建议 |
|---|---|---|
| [markedjs/marked](https://github.com/markedjs/marked) | 原生 JS，GFM 表格/删除线，tokenize→walkTokens→renderer；速度快；不负责 HTML 净化 | 当前原生 JS 前端的最轻替代方案 |
| [cure53/DOMPurify](https://github.com/cure53/DOMPurify) | 浏览器端标准 XSS 净化，URI、属性、DOM clobbering、Trusted Types 防护 | 若引入 marked，必须 `DOMPurify.sanitize(marked.parse(text))`；禁止只用 marked 的 URL 清理 |
| [executablebooks/markdown-it-py](https://github.com/executablebooks/markdown-it-py) | CommonMark/GFM、footnote/admonition/alert 插件丰富 | 更适合服务端文档站；当前 FastAPI+原生 JS UI 引入它收益不如 marked+DOMPurify |
| [mermaid-js/mermaid](https://github.com/mermaid-js/mermaid) | strict/sandbox 安全级别、图表表达强 | 暂不引入；只有明确需要流程图时，在完整消息到达后渲染，不能每 token 重跑 |

---

## 三、当前数据源处理审计

### 1. 已有优势

- `vendor_router.py` 实现方法级 provider chain、瞬态错误重试、冷却、route trace、空数据 fallback。
- `vendor_throttle.py` 对 AkShare/东财/BaoStock/mootdx 等有最小间隔、jitter 和进程内熔断。
- `contracts.py` 对日线、ETF 日线、新闻、板块、ETF spot 等有 canonical Pydantic 校验。
- `LocalCache` 已形成 SQLite 日线主存 + Parquet/JSON 产物，日线有 qfq 标度变化重建逻辑。
- DataAgent 六阶段产物利于审计；cache readiness、data health、后台预热和冷缓存续流已经比多数 demo 完整。
- 风险名单当前缓存不再只有 5 只启发式名单：工作树中的 `risk_2026-08-10.json` 有 ST 205、停牌 4；但来源元数据仍不足。

### 2. 关键缺口

#### P0-D1：PIT 设计存在，生产执行不足

`core/point_in_time.py` 定义了 `event_time/available_at/ingested_at/source/vendor_version`，设计文档也要求四时间字段，但多数 collector/cache record 没有统一携带。后果：历史回放无法证明“当时真的可见”，尤其财报、公告、ST/停牌、板块成分和后续修正资金数据。

**建议**：所有 provider 输出先包成统一 `DataEnvelope[T]`：`as_of/trade_date/event_time/available_at/ingested_at/source/source_endpoint/schema_version/vendor_version/raw_hash/quality_flags/payload`。PIT 校验应在 clean/analyze 前执行，而不是只保留一个未被主链消费的 dataclass。

#### P0-D2：数据名称与真实语义冲突

当前 `northbound_top10_2026-08-10.json` 的记录 `_source="dragon_tiger"`，说明“北向十大”在缺源时被龙虎榜 proxy 填充。proxy 可以作为市场活跃度信号，但不能叫 northbound，也不能让 Agent 当成外资行为证据。

**建议**：删掉语义伪装。Schema 明确 `metric_kind=northbound|dragon_tiger_proxy`、`is_proxy`、`proxy_reason`；数据不足应触发 degraded/insufficient，而不是以名字伪装为成功。

#### P0-D3：contract 覆盖面不完整

当前 canonical contract 主要覆盖日线、新闻、板块和 ETF spot；资金流、财务、风险名单、估值、龙虎榜/北向等仍容易原样透传。跨 provider 字段单位、符号、日期和空值语义可能漂移。

**建议**：优先补 `CapitalFlowRecord`、`FinancialSnapshotRecord`、`RiskStatusRecord`、`ValuationRecord`、`MarketActivityRecord`；每个 schema 要明确金额单位、百分比单位、复权方式、时间语义和 `source`。

#### P1-D4：配置链不等于实现链

部分配置列出 `efinance/akshare/eastmoney`，但相关 method 的注册实现可能只有 local_cache。UI/健康检查不能仅展示配置中的 provider，必须展示“configured / registered / last_success / last_error / freshness / row_count”。

#### P1-D5：同源故障被误认为多源冗余

AKShare 的部分日线/ETF/新闻实际也是对东财 endpoint 的封装。`eastmoney direct → akshare` 不一定是独立供应商回退。应给 provider 增加 `upstream_family`，在 readiness 中计算独立上游数量。

#### P1-D6：缓存目录与元数据需统一

代码实际主要使用 `results_dir/local_cache`，配置还有 `ATA_DATA_CACHE_DIR`。需要统一职责：一个用于可复用缓存，一个用于 run artifact；缓存必须保存 manifest/checksum/schema version/provenance，不应只依赖文件名日期判断 fresh。

### 3. 数据覆盖建议

- **保留/加强**：东财 EOD 日线主源；mootdx/BaoStock 独立兜底；AKShare 扩展接口；ETF spot/日线；板块与风险名单。
- **优先补齐**：公告原文与披露时间、企业行动/复权因子版本、ETF 申赎/规模/份额（如可合法取得）、完整 ST/停牌/退市 provenance、真实北向数据或明确移除北向命名。
- **按预算可选**：Tushare Pro 财务/复权/日历；不要让付费源成为免费部署必需项。
- **暂不追求**：盘中 tick/盘口深度、社交媒体另类数据。项目定位是盘后研究，先把 EOD PIT 做对。

---

## 四、Agent、Prompt、Skill 与 Tool 审计

### 1. 实际运行架构

当前真实路径是 LangGraph，而不是 README/设计文档中的 AutoGen 或旧 `graph/workflow.py`：

`Supervisor → Round 1 四 worker 并行（market/event/analysis/risk）→ collect_round1 → Moderator 提问 → Round 2 四 worker 并行 → Moderator 长报告 + 结构化 verdict`。

优点：
- 显式拓扑和并行 reducer；
- worker 数据视图隔离；
- `force_neutral` 确定性规则；
- Moderator 人读报告与机读 JSON 双通道；
- 工具集中白名单；
- `MemorySaver` 以 conversation_id 支持多轮；
- SSE token/thought/evidence/verdict 分层。

### 2. 主要问题

#### P0-A1：两套 Prompt 事实源与版本漂移

`agents/specs.py` 注册 8 个 key；生产圆桌 prompt 来自 `roundtable/skills/*.py`。同一角色版本不同，例如 market spec 1.0.0、skill 1.11.0；event 1.1.0、skill 1.14.0。修改 prompt 时无法保证两处同步。

**建议**：选一个单一事实源。最合理的是让 `RoundtableSkill` 引用/扩展 `AgentSkillSpec`，或从同一 immutable spec 生成 system prompt、tool policy、输出 schema和测试快照。版本只保留一个 `prompt_version`。

#### P0-A2：文档与运行时严重漂移

AGENTS/README/设计文档仍出现 AutoGen、11/17 Agent、Backtest Agent、Report/Approval、旧 graph 节点；实际 spec 是 8 key，生产圆桌是 5 角色。文档漂移会直接误导后续 Agent 和维护者。

**建议**：把“设计愿景”和“当前实现”拆开。自动生成 Agent registry、工具矩阵、图拓扑摘要进入文档，CI 校验数量/版本/ADR 引用。

#### P0-A3：失败语义需要区分三类

借鉴 ai-hedge-fund：
- 数据层损坏/快照不可信：**fail loud**；
- LLM 调用/解析失败：**abstain**；
- 数据完整但观点为中性：**neutral**。

目前项目的 insufficient、neutral、worker error、WATCH 部分混在一起。`abstain` 不能进入 consensus 分母，真实 neutral 才能作为观点。

#### P1-A4：工具协议和 provider capability 不统一

OpenAI-compatible 路径支持原生 function calling；Anthropic 路径没有等价工具支持时可能静默失能。prompt 中仍残留要求输出 `{"tool":...}` 的旧文本协议提示，与原生 tools 双轨冲突。

**建议**：建立 provider capability matrix：`native_tools/structured_output/stream_reasoning/json_schema`；启动时校验。只保留原生 tool call；不支持时显式禁用并报告，不静默退化。工具执行统一 `ToolResult`：`call_id/name/args_hash/status/started_at/elapsed_ms/source_ids/result/error/retryable/truncated`。

#### P1-A5：工具治理还缺超时、结果 schema 与审计

已有白名单和参数过滤是强项，但还应补：单工具 timeout、返回 schema、最大 payload、错误分类、重试策略、缓存策略、来源证据 ID、敏感参数遮罩。工具结果不能只截成 800 字符文本回注而丢失机器可读结构。

#### P1-A6：结构化信号层缺失

四个 worker 直接产报告，Moderator 再裁定。建议增加轻量 `AgentSignal`，不是新增 Agent：`stance/score/confidence/abstained/data_status/evidence_ids/invalid_conditions/horizon`。报告由 signal 渲染，Moderator 读取 signal + 摘要；这样才能做一致的投票、归因和回测。

---

## 五、Memory 审计

### 1. 现有能力

- JSONL 持久化；conversation/decision/summary 分类；
- 按 ticker 取近期记录；
- 长会话窗口+摘要；
- MemorySaver 支持当前会话 checkpoint；
- reflection audit 可按需检查 unsupported/overreach/stale/contradiction。

### 2. 核心缺口

设计文档承诺 PostgreSQL+ChromaDB、相似成功/失败案例、Agent 评分、1/3/5/10 日绩效和延迟反思；当前实现主要是 JSONL 写读和摘要。`store_decision` 写入 `pending/outcome/reflection` 空位，但没有生产路径回填 outcome。

这意味着 Memory 目前更接近“历史聊天记录”，还不是“可学习的交易记忆”。摘要不能替代 outcome。

### 3. 推荐闭环

借鉴 TradingAgents，但按板块 ETF 场景调整：

1. verdict 后写 `DecisionMemory`：decision_id、trade_date、target ETF、benchmark、horizon、signal、evidence、prompt_version、data_snapshot_hash、pending=true。
2. 每次 EOD build cache 后跑 deterministic resolver，结算已到 1/3/5/10 交易日的 raw return、benchmark return、excess return、MDD、tradability、invalid-condition hit。
3. 只有 outcome 数据齐全后调用一次短反思，输出 2-4 句 lesson；失败不阻塞 outcome 写入。
4. 召回优先结构化过滤：相同 regime/sector/alpha/horizon；再用文本或 embedding 排序。成功与失败各取 N 条，避免幸存者偏差。
5. `pending` 永不因 rotation 删除；resolved 才按容量、年龄和质量淘汰。
6. 对 Agent 做离线 attribution，不让 Memory Agent参与当次裁定；abstained/insufficient/forced-neutral 不进入归因。

短期不必立即上 PostgreSQL/ChromaDB。SQLite + JSON/Parquet 即可先把 outcome 闭环做对；向量检索等样本量达到数百后再评估。

---

## 六、输出格式与可读性

### 1. 当前状态

后端已经有 `verdict`、`final_reply`、`full_report`，前端按 Agent timeline 展示；`utils.js::md()` 先 escape 再做正则渲染，原始 HTML 不会直接执行，安全性较好。缺点是 Markdown 兼容不完整：链接、脚注、callout、复杂嵌套列表、稳定表格等不足；正则渲染长期维护成本高。

### 2. 推荐方案

采用 **marked + DOMPurify**，本地锁定版本与静态资源，不从公共 CDN 动态加载：

```js
const unsafe = marked.parse(markdown, { gfm: true, breaks: false });
const safe = DOMPurify.sanitize(unsafe, {
  USE_PROFILES: { html: true },
  FORBID_TAGS: ['style', 'iframe', 'object', 'embed'],
  FORBID_ATTR: ['style', 'onerror', 'onclick']
});
container.innerHTML = safe;
```

流式阶段继续用轻量纯文本/当前 `md()`，只在完整 `agent_evidence` 或 `final_reply` 到达后做一次完整 Markdown 渲染，避免每 token 解析整篇报告。

### 3. 报告信息架构

最终报告建议固定为：

1. **一句话结论**：RECOMMEND/WATCH/REJECT + confidence + 数据状态。
2. **候选 ETF 表**：代码、名称、结论、核心 Alpha、流动性、持有窗口、失效条件。
3. **证据链**：每条结论绑定 `[ev_xxxxx]`，点击展开来源、时间、provider、freshness。
4. **支持与反对**：至少各一栏，防止只展示正向叙事。
5. **风险与不可成交条件**：硬风控和软警告分开。
6. **数据完整性**：缺失域、proxy、最后更新时间、独立上游数量。
7. **行动项**：下一交易日只给观察条件，不给保证性措辞。
8. **方法与免责声明**：折叠显示。

Agent 中间报告保持角色差异，但都应输出同一 header：`role/prompt_version/data_status/stance/confidence/evidence_ids/tool_calls`。正文模板可不同。

---

## 七、分阶段整改优先级

### P0：先修事实与闭环（不增加 Agent）

1. 统一数据 envelope/PIT/provenance，并禁止 proxy 冒充真实指标。
2. 补资金、财务、风险、估值等 canonical schema。
3. 实现 pending decision 的 1/3/5/10 日 outcome resolver；先 deterministic，再 LLM reflection。
4. 合并 spec/skill 单一事实源，统一 prompt version；修正文档 Agent 数量、实际 LangGraph 拓扑和缺失 ADR 引用。
5. 引入 `abstain`，明确 data error / LLM error / neutral 三类失败合同。

### P1：提高稳定性与可解释性

6. 增加 `AgentSignal` 中间 schema，报告与裁定都从结构化信号生成。
7. provider capability matrix；移除 JSON 文本工具协议；统一 ToolResult、timeout、审计和结果 schema。
8. 保存每次重要 LLM 决策的 prompt hash、response、model、usage、tool trace、data snapshot hash；设置 TTL 和脱敏。
9. marked+DOMPurify 替换自研完整 Markdown 渲染；证据 ID 可点击；固定最终报告信息架构。
10. checkpoint 加 graph/prompt signature，避免改图或改 prompt 后恢复旧状态。

### P2：样本积累后再做

11. 按 regime/alpha/horizon 的检索与 embedding memory。
12. 多 Agent vs 单 Agent、无 Round 2、无 Memory 的 ablation recorder。
13. 可选 Tushare Pro 数据 tier；ETF 份额/申赎等增强数据。
14. Mermaid、PDF 导出、复杂可视化。

### 明确不建议

- 不回迁 AutoGen；
- 不因为 TradingAgents 有 11 Agent 就继续加角色；
- 不立即上 PostgreSQL/ChromaDB；
- 不引入 QuantConnect Lean 或 qlib 重写现有数据管线；
- 不把 LLM reflection 当作收益结算；
- 不让软风控或 Moderator 覆盖 `hard_risk.py`。

---

## 八、建议的验收指标

- 数据：100% 进入 Agent 的关键记录有 source、available_at、ingested_at、schema_version；proxy 零伪装；PIT 回放测试覆盖财报/公告/ST/板块成分。
- Agent：spec/skill 版本唯一；registry、工具矩阵和文档 CI 一致；结构化解析成功率 >99%；不支持 tools 的 provider 启动即报警。
- Memory：pending 到期结算率 >95%；1/3/5/10 日 outcome 可重算；失败样本召回占比 ≥50%；forced-neutral 不进入 attribution。
- Tool：每次调用都有 call_id、耗时、状态、来源和截断标记；超时不会拖死整轮。
- 报告：每个 ETF 结论都有 evidence、horizon、invalid condition、data status；复杂 Markdown 的 XSS 测试与 GFM 表格测试通过。
- 业务：先证明多 Agent 相对规则/单 Agent在 5 日净超额、最大回撤或误报率至少一项有稳定增益，再增加系统复杂度。

## 九、最终判断

项目方案设计的核心原则是对的：LLM 负责解释和质询，数据/风险保持确定性；板块 ETF 比直接个股交易更适合当前数据质量；LangGraph 显式双轮优于自由 GroupChat。下一阶段应从“让 Agent 更会说”转向“让每个结论有正确时间、真实来源、可结算 outcome 和可回放证据”。当数据/PIT和 Memory outcome 闭环完成后，多智能体架构才真正具有可验证价值。
