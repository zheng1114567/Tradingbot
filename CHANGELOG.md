# Changelog

本文件遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 规范，版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。
仓库规约见 [AGENTS.md § 6 必守工程实践](./AGENTS.md)。

## [Unreleased]

### Changed
- **圆桌报告结构 + UI 重复修复 (2026-08-10, 用户反馈)** — ① 4 角色报告统一为
  「结论先行 → 证据表(分析) → 触发条件 → 推荐原因 → 数据不足(最后)」，去掉
  「(仿 TradingAgents)」字样；② Risk 注入硬风控阈值原文（日成交额 < 1000万 →
  veto）+ 数字自检（修复「0.25亿 < 500万元」式单位矛盾）；③ Analysis/Event 禁止
  引用 prompt 中不存在的规则编号（修复编造「ADR-0022 第6条/兜底+1规则」）；④
  Event 无事件支撑时输出「无事件驱动板块」不再硬圈与 Market 相同板块；⑤ 数据口径
  段仅在缺失/冲突时写，无问题不占位；⑥ UI：verdict 卡 reasoning 改为一句理由
  （`_extract_verdict_reasoning`），完整报告折叠为「查看完整报告」details 并剥离
  JSON 契约块（修复总结卡下方重复渲染）。skill 版本 market 1.13 / analysis 1.14 /
  event 1.16 / risk 1.16 / moderator 2.1。详见
  `docs/research/2026-08-10-roundtable-report-quality-and-ui-dedup.md`。
- **圆桌报告结论段显式化 (2026-08-10, 二轮用户反馈)** — 复测发现 4 agent 全部跳过
  第一行结论、直接从小节开始，且出现两类新幻觉。修复：① 报告结构改为显式小节
  「`## 结论`(第一段必是结论, 禁数据不足开头) → `## 分析`(证据表) → `## 推荐` →
  `## 触发条件` → `## 数据不足`(最后)」，`_OUTPUT_FORMAT_STYLE` 固定小节顺序；②
  Risk/Moderator 禁止引用「ADR-0027 第X条」式臆造条款编号（阈值只用数字描述）；③
  Analysis 拥挤度分级禁自创区间（如 [80,120)）；④ verdict 卡 contradictions 正则
  fallback 收紧（过滤立场词/连接词开头、纯数字配对，消灭「WATCH 与 首板82家 数据
  矛盾」垃圾文本）。skill 版本 market 1.14 / analysis 1.15 / event 1.17 / risk
  1.17 / moderator 2.2。
- **历史/追问加载只显示总结摘要 (2026-08-14, 用户反馈)** — 继续对话
  (打开旧会话) 时 `loadConversationIntoChat` 用 `renderAssistantMessage` 渲染
  后端存的完整 answer 长文 → "很丑且不完整"。`_persist_conversation_history`
  落库前改为 `_extract_verdict_reasoning` 提取一句话理由 (Moderator 理由/决策),
  完整报告只在当轮 SSE 流展示, 不落库。同时修 `_extract_verdict_reasoning`
  理由正则 (尾部空格要求 → `[^
]+`, 之前抓不到理由行只回决策)。
- **UI: 移除「查看完整报告」折叠区 (2026-08-14, 用户反馈)** — 完整报告
  (4 Agent 立场表等) 已在前面对话流逐角色完整展示, final_reply 再折叠一份
  是重复。前端 timeline.js renderFinalReply 删掉 .full-report-wrap details,
  只渲染 verdict 总结卡; 后端 console.py 不再透传 full_report (置空兼容)。
  测试: test_render_final_reply_full_report 更新为断言不渲染折叠容器。
- **东财 API 域名切换 push2→push2delay (2026-08-14)** — 根因: 本机网络对
  `push2.eastmoney.com` / `push2his.eastmoney.com` 全部 `RemoteDisconnected`
  (DPI 屏蔽), 而 akshare 用 `push2ex`/`push2delay` 正常访问 → 不是东财封
  IP, 是项目写死了被断的域名。切换: ① `_eastmoney_diff` (delisting /
  suspended / st_status / limit_up) 走 `_EASTMONEY_MAIN_URLS` (push2delay
  优先, push2 备用); ② get_sector / get_capital_flow 同切换; ③ get_daily /
  get_etf_daily 改 `_EASTMONEY_KLINE_URLS` (注: push2delay **无 kline 端点**,  返回空 — 日线仍由 mootdx TCP 主源/腾讯兜底, 预期行为); ④ 新增
  `_em_request_json` 多 host 顺序重试; 清理死代码 `_EM_HEADERS`/
  `_EASTMONEY_API`。实测: get_delisting 4 只、get_sector 养殖业 +4.58%、
  get_capital_flow 5 行全部恢复真实数据 (此前 NO_DATA / 空)。
- **mootdx get_daily 修复 (2026-08-14)** — `get_daily_mootdx` 的 ``end``
  解析为当天 00:00, 而 mootdx 日线时间戳是 15:00 收盘 → ``trade_date <= end``
  把当天全部过滤, get_daily 永远报 "No mootdx daily data in range" → vendor
  链退化到 baostock/eastmoney, build_cache 无法录入当日数据。end 改为次日
  00:00 闭合区间。实测 `route_to_vendor("get_daily", 000001.SH, 2026-08-10~08-10)`
  恢复返回当天 1 行 (mootdx 命中)。
- **sector_ranking 空覆盖保护 (2026-08-14)** — `_cache_sector_ranking`
  efinance 抖动/限流拉空时无条件覆盖写空数组, 毁掉好的缓存 (build 日志
  "Sector ranking: 0 sectors ranked" 连锁反应: board_index 空 → probe_codes
  空 → rankings 0)。与 board_index 同款保护: 空结果保留旧缓存。实测恢复
  271 sectors (养殖业 +4.58% 领先)。
- **web 卡死修复 (2026-08-14, health 端点冻结事件循环)** — 根因:
  `api_data_health` (async) 内同步执行 `build_local_cache_readiness`, 其中
  `_daily_manifest_check` 遍历 daily 目录 6397 个 parquet 全量 `read_parquet`
  ≈ 37s/次 → 冻结 uvicorn 事件循环, 所有请求 (roundtable SSE / scan /
  health 自身) 排队超时, 表现为"卡住"。修复三层: ① `api_data_health` 的
  cache_readiness / envelope / outcome 快照改 `asyncio.to_thread` 丢线程池;
  ② `_daily_manifest_check` 改 SQLite 主读 (`DailyStore.tickers_covering`
  单条 SELECT DISTINCT + 全量 ticker 集合短路, 已迁移 ticker 不再回退
  parquet) — 38s→3.5s; ③ `build_local_cache_readiness` 60s TTL 结果缓存 +
  `_daily_file_covers` 列投影 + 进程级缓存。实测 health 37s → 0.14s (260x),
  并发 3 请求全部 0.1-0.3s 返回, 事件循环不再冻结。
- **数据源提速 (2026-08-14)** — ① `enrich_news_full_text` 新闻全文抓取改并发
  (ThreadPool, 每条独立, 输出保序; 实测 6 条 0.1s 抓取 600ms→~110ms); ②
  `_scan_hot_sectors` 板块成分股抓取 sector 级并发 (受 vendor_throttle 进程级
  限流保护, 只重叠网络等待); ③ `collect_ticker_data` daily + capital_flow 并行
  (news 保持串行, 因已有 lru_cache + 内部并发, 避免过度冲击免费新闻源);
  ④ 扫描 worker 默认 4→8 (env `ATA_SCAN_COLLECT_WORKERS`); ⑤ 新闻 live 路由
  `_retry_max=0` 快速失败 (新闻源重试不会成功, 曾实测拖到 17s+)。
- **web 扫描路径缓存优先 + 按需抓取提速 (2026-08-14)** — ① `collect_shared_data`
  8 个共享抓取并发 (原串行); ② `scan_streaming` SSE 逐票收集改并发 (事件流
  保持原顺序, 前端只作计数不依赖交错); ③ 语义不变: 仍走 `live_fallback`
  (local_cache 优先, miss 时 vendor_router 在线降级链按需抓取并回填), 不做
  强制全量预取 — 缓存有限时按需抓取正是预期行为。

### Added
- **数据源收敛 (2026-08-10, 东财 DPI 屏蔽全替代)** — ① mootdx 通达信 TCP 通道激活
  (可达服务器探测 + thread-local 连接池防 socket 泄漏): A 股全市场日线 (8 线程 43ms/只,
  5000 只 ≈ 3 分钟) + 沪深300 指数基准; ② 腾讯批量 PE/PB 估值 (qt.gtimg.cn 不封 IP,
  107 行业含 PE/PB 分位 + 样本数, 替代 tushare 无权限/东财屏蔽); ③ 天天基金 ETF 前十大
  持仓 (fundf10 域可用, 支持港股 5 位代码, 512010=药明 29.2%); ④ 腾讯 fqkline ETF 日线
  (512010 等候选 ETF 不再缺日线); ⑤ baostock 估值恢复 (peTTM/pbMRQ, login socket 超时保护)。
- **DataAgent 缺失时确定性自主补数据** — `_try_fast_ready` 三态: 全就绪→快速 ready;
  有缺失→确定性调 trigger_data_collection (refresh/build) 补齐再复查; 仍缺→走 LLM 判断
  (可 sync_full_market_daily 全市场 A 股 + ETF)。不再依赖 LLM 决定"补不补"。
- **缓存保护 (防"能拿却拿不到")** — ① `route_to_vendor` 参数过滤 (`allow_online_repair`
  不再透传给不接收的 vendor, 东财冷却时 get_daily 全链失败根因); ② DailyStore 迁移完成
  标记 (5799 文件防重复扫描 + 日志降 debug, "回答完还在接收数据"修复); ③ board_index 空结果
  不覆盖旧缓存 (efinance 拉空保住 485 板块映射); ④ 估值样本 0 时腾讯真实样本版覆盖;
  ⑤ `get_capital_flow` 补 code/trade_date 字段修 schema drift。
- **圆桌报告质量收敛** — ① skill 强制推荐段 (仿 TradingAgents): Market→推荐板块 /
  Analysis→推荐ETF / Event→事件驱动板块 / Risk→风控结论, 禁止"无推荐"(版本 +0.1);
  ② R2 精简 prompt (只答针对自己的提问, 不重复完整报告, 提速 27-40%); ③ R1 强制
  证据表 + 推荐段 (防 Analysis 缺表格); ④ 证据门禁误伤修复 (推荐理由只剥高危声明,
  "29.99亿"vs"299,900万"不再误剥); ⑤ 基于已有数据规则 (缺失只在影响结论时一句话带过,
  禁止逐字段罗列缺失清单); ⑥ 委比注入 (order_ratio, 买卖盘压力)。
- **前端 agent 完整发言进对话流** — agent_speak 含 Markdown 表格渲染到对话气泡
  (不依赖角色卡展开, seat+round 去重防 SSE 重连重复)。
- **沪深300 基准注入** — tier1.factors 含基准 (mootdx 指数, 分析日过滤防未来泄漏),
  Analysis 不再报"基准对比缺失"; 子板块个股涨跌分布 (industry_map + daily 聚合)。
- **Sprint 0 · DataEnvelope + PIT + Proxy 禁伪装 + Outcome Resolver (2026-08-10)** —
  对应 ADR-0030/0031/0035 与 Sprint 计划
  `docs/superpowers/plans/2026-08-10-p0-data-and-memory.md`：
  - `data_agent/envelope.py` 新增 `DataEnvelope[T]` 单一事实源（envelope_version=v1，
    `as_of_date/event_time/available_at/ingested_at/source/source_endpoint/upstream_family/
    schema_version/vendor_version/raw_hash/quality_flags/is_proxy/proxy_reason`）；
  - `contracts.py` 新增 `BaseEnvelopeFields` mixin + 3 个新 canonical schema
    `CapitalFlowRecord/RiskStatusRecord/ValuationRecord`；
  - `vendor_router.route_to_vendor` 返回 `meta`（`is_proxy/proxy_reason/
    method_data_status/independent_upstream_count`）；
  - `build_cache` 写盘同步生成 `.meta.json` sidecar，proxy 数据文件名带 `_proxy_`；
  - `scripts/backfill_envelope.py` 老缓存一次性补 `envelope_version="legacy"` +
    `legacy_unknown=true`，命中 `northbound_top10_*` 文件改 `*_proxy_*`；
  - `market_hotspot._worker_specs` 注入 `block_proxy_methods`，
    4 角色 skill prompt 头部加"proxy 旁证"硬约束；
  - `agents/outcome_resolver.py` deterministic outcome 结算（1/3/5/10 日）
    接入 `build_cache` EOD 钩子；
  - `/api/v1/data/health` 暴露 `envelope_summary.{is_proxy_count,
    legacy_unknown_count, last_ingested_at}`；
  - 文档：`docs/research/2026-08-10-github-benchmark-and-replan.md`、
    `docs/research/2026-08-10-deepseek-v4-flash-external-review.md`、
    `docs/ADR/0030-data-envelope-pit.md`、`docs/ADR/0031-no-proxy-impersonation.md`。

### Fixed
- **GitHub 对标后的决策契约漂移修复 (2026-08-10)**：主线继续保持 LangGraph supervisor 圆桌；当前文档/用户可见标签从旧 AutoGen/GraphFlow 口径统一为 `collect_round1/force_neutral` + Moderator 结构化终裁；非法/缺失终裁 JSON 现在统一 `moderator_json_missing` fail-fast，不再从散文提取 WATCH 或用候选池补造推荐；硬风控逻辑未改。
- **冷缓存默认实时兜底 (2026-08-10)**：市场热点遇冷缓存时默认启动后台构建并继续走 `live_fallback` 实时补抓；前端不再暴露额外按钮，也不传 `force_live`。
- **数据源模式显式化 (2026-08-10)**：`MarketScanner` 新增 `data_mode=offline_strict|live_fallback|background_build`，旧 `cache_only/auto_refresh_cache` 仍兼容但冲突时报错；web 入口显式使用 `live_fallback`，DataAgent 使用 `background_build/offline_strict`，避免布尔开关再把实时兜底改丢。
- **数据源实时兜底 (2026-08-10)**：web 市场热点主链路和 `/api/v1/scan/stream` 不再把 `MarketScanner` 写死为 `cache_only=True`；冷缓存后台构建照常启动，前台继续走 `vendor_router` 的 local_cache → 在线供应商降级链，避免“缓存拿不到就不实时抓”。
- **未来日期直接报错 / 节假日回落 (2026-08-13)**：`effective_data_trade_date` 对未来日期抛 `FutureDateError`（不再静默回落），console 用户路径转友好错误 `future_trade_date`；节假日/周末仍回落上一交易日；`resolve_data_trade_date`（health 探针）兼容未来日期回落。
- **worker 跨轮工具记忆 (2026-08-13)**：Round 1 已调工具拿到的数据存 `tool_memory`，Round 2 追问时从记忆注入 user 消息（"第一轮工具记忆，勿重复调工具"），避免重复调用 + 防止追问压力下编造数字圆场。
- **主 Agent / System Agent 本轮对话记忆 (2026-08-13)**：多轮追问（同 conversation_id）时，上一轮 Q/A 结论注入 4 个通道——worker Round 1（分析连续性）、Moderator 提问、Moderator 终裁、supervisor 路由；worker Round 2 只需第一轮报告 + 工具记忆（用户明确：worker 一次性记忆即可，主 Agent 需要本轮对话记忆）。
- **out_of_scope 误拒答保护 (2026-08-13)**：LLM 路由把"分析一下 2026-08-05 的板块轮动情况"误判 out_of_scope → 拒答 0 发言。加 `_is_out_of_scope_protected()` 关键词保护（含板块/轮动/ETF/行情/A股/政策等量化词时强制派 worker），闲聊/编程/天气仍正确拒答。
- **Risk 角色越界修复 (2026-08-13)**：Risk 边界明确只允许 neutral/downgrade/veto，禁止输出 WATCH/INCLUDE/EXCLUDE（此前追问后出现"修正为 WATCH"越界）。
- **Event 反幻觉加强 (2026-08-13)**：Moderator 追问时若工具未返回具体数字（权重%/页码/日期），必须写 [数据缺失: 未查到]，禁止编造精确数字圆场（实测 web_search 返回空时 LLM 编造"权重2.17%季报第12页"）。
- 前端 md 表格渲染重写 (v13, 2026-08-13)：彻底修复多行表格只渲染第一行的 bug（旧实现用 `gm` multiline 正则，`$` 在每行行尾匹配，非贪婪 body 只吃到第一行数据）。改为逐行扫描提取表格（参考 marked 的 block matcher + markdown-table-repair 规范化）：① 表格体遇到空行/标题/列表/引用/代码/hr 自动终止，表格后的正文/标题/JSON 不再被吞；② 表格提取提前到标题/加粗替换之前（否则 `## 标题` 已被替换成 `<h2>` 导致块边界检测失效、标题被吞）；③ 单元格内 **加粗**/删除线由 `_inlineCell` 内联处理；④ fuzzy 表头（无竖线变体）同步改行扫描。新增 3 个回归测试锁定多行/标题/内联/fuzzy/列表后接场景。
- 修复前端 Markdown 表格对末行无换行及混合表格格式的漏渲染。
- DataPrep 仅将必需缓存缺口视为阻断，可选新闻/估值/ETF 日线缺失改为降级说明。
- 前端圆桌无进展超时由 120 秒调整为 600 秒，与后端圆桌预算一致。
- 消除 Agent“完整分节报告”与“正文不超过 200 字/强制总结表”的冲突，数据不足时仍要求输出已知数据、缺失字段和中性结论。
- 对齐 Market 的资金代理口径与 worker 输入，避免北向实时停披时把已有板块资金数据误判为全部缺失；同步升级四个圆桌 skill 版本。
- 圆桌四角色报告改为「结论 + 证据表」结构，禁止再按『动量/估值/拥挤度』等因子逐段机械枚举；Round 2 回应同样改用「追问/回答/数据口径/是否修正」回应表。skill 版本 bump（market 1.9→1.10 / event 1.11→1.12 / analysis 1.10→1.11 / risk 1.11→1.12）。
- 表格语法强制标准竖线：每行以 | 开头结尾、列间单竖线分隔（禁止空格分隔列）、分隔行完整书写 |---|、表格前后各空一行；前端流式 token 阶段检测到未完成表格时降级纯文本占位，等 agent_speak 完整事件再一次性 md() 渲染。
- 控制台 md 调试：`?md_debug=1` 时打印 md 原文与渲染诊断，区分「格式问题」(LLM 未按模板输出竖线表格) 与「样式问题」(表格已渲染但 CSS 不对)。
- **e2e probe 修复 (2026-08-13)**：工具轮次 LLM 只返回 tool_calls 无正文时不再 emit 空 speak（原逻辑每次 LLM 调用都发 speak，出现空发言卡且 _number_rounds 误计轮次）；四个圆桌 skill 加反幻觉边界规则（禁止编造数据源字段名/表名/时间戳/样本数/权重，注入 context 未给出的元数据一律 [数据缺失]），Analysis 强制综合分逐项演算一致。skill 版本 bump（market 1.10→1.11 / event 1.12→1.13 / analysis 1.11→1.12 / risk 1.12→1.13）。

### Added
- **feat(ui): v11.2 圆桌报告可读性 + 进度可视化 (2026-08-13)** — 用户反馈批量修复:
  - **auditor 幽灵卡修复**: Auditor_Agent 的 seat_id 归一为 moderator, 不再出现
    永不更新的 "SEAT AUDITOR · 等待输入" 卡 (auditor = 终裁官, 兼任 Moderator)
  - **报告总结卡图标**: 文本字形 ⛯ (渲染似 "OD") → 剪贴板对勾 SVG 图标
  - **实时进度卡**: 补齐 thinking 子步骤 (意图分析/LLM 推理/数据路由) + 6 阶段
    chips (准备数据/Market/Event/Analysis/Risk/Moderator) — CSS 早就在但从未渲染
  - **AI 回答框收窄**: .msg.bot .bubble-wrap 全宽 → 83% (介于 4/5 与 7/8)
  - **工具调用只显示累计次数**: 不再逐条列出工具明细 (每 agent 一个计数胶囊)
  - **表格容错渲染** (utils.js): 兼容 LLM 表头无 | / 数据行混合 | 与空格分隔的变体
  - **报告紧凑排版**: role-card 报告行距收紧 + 合并一句一行的 <br> (market 报告
    不再"很多分行很丑")
  - **圆桌 prompt 收紧** (roundtable_engine._OUTPUT_FORMAT_STYLE, 参考
    TradingAgents 表格 + india-trade-cli 简洁/明确立场): 表格每行必须带 |、
    正文禁止一句一行、结尾必须给 INCLUDE/WATCH/EXCLUDE 立场; 4 worker +
    Moderator skill 版本 +0.1
- **fix(llm): 默认模型统一为通义千问 (2026-08-09)** — 后端默认
  qwen-plus 不变; 前端设置面板改为服务端 active provider (qwen) 优先显示,
  localStorage 残留的旧 provider (deepseek) 不再覆盖默认; 请求 header 的
  provider/model 仅在配套 apiKey 存在时才发送 (无 key 残留回退 qwen),
  消除"设置面板 DeepSeek / 实际连接千问"不一致。
- **feat(ui): v11.1 反馈批量修复 (2026-08-12)** — 玻璃质感按用户要求全部移除,
  回归暖白极简纯色卡; 所有框统一宽度 920px (不再全屏); 占位卡隐藏头像/头部,
  标题与深度思考卡对齐; 深度思考卡整体可折叠 (think-head 折叠按钮);
  角色卡删除「立场/置信度」底部条; 工具只显示「⚙ 调用工具 N 次」;
  修复 R2 卡无法折叠 bug; 报告总结卡加回 🔍挑刺按钮;
  4 角色 respond_template 改「简短报告 + Markdown 表格」输出。
- **fix(ui): v10.6 玻璃效果按经典配方重做 (2026-08-12)** — 参考
  `Amani-dot/GLASSMORPHISM-CARD-` (★52) 的真实实现: 之前光斑太淡
  (rgba 0.2-0.4 + blur 70px) + 卡片太实 (0.42-0.52 白) → 玻璃显不出来。
  重做: thread 背景高饱和色块 (橙 0.55 / 绿 0.48 / 紫 0.46 径向渐变),
  卡片大幅透明 (0.28-0.35 白) + blur 16-18px + 左上玻璃高光 sheen,
  背景颜色清晰透出 + 磨砂模糊肉眼可见。
- **fix(ui): v10.5 玻璃效果真正可见 (2026-08-12)** — 根因: 卡片在 `.thread` 滚动容器内,
  body 上 `position:fixed` 的光斑被滚动容器隔离, backdrop-filter 采样不到 → 卡片透不出玻璃。
  修复: 光斑直接画在 `.thread` 背景上 (radial-gradient ×3 + background-attachment:local),
  卡片 0.48-0.58 半透明白 + blur 18-22px 磨砂, 暖橙/绿/紫光斑透出 (参考 css.glass 配方)。
- **feat(roundtable): 输出格式规范化 + UI 字体调小 (2026-08-09)** — 参考
  TradingAgents / TradingAgents-astock / Vibe-Trading 业界做法:
  - **sub Agent 必采清单**: Market/Event/Analysis/Risk 四个 skill 的 output_contract
    追加「📋 必采清单」— 强制数据点必须出现在报告中, 缺失标 `[数据缺失: xxx]`
    (解决信息量少/漏报); 版本号 +0.1
  - **System 最终报告 = 完整 Markdown 长报告**: console.py 的 final_reply 新增
    `full_report` 字段原样透传 Moderator 完整报告 (不再剥 `#` 标题); 前端
    timeline.js 渲染 `.full-report` 长报告 (裁定→四 agent 摘要→立场对比表→
    矛盾清单→下一步), verdict 卡降为报告上方摘要条
  - **Moderator 报告补结构**: finalize_template 加「矛盾清单」表
    (矛盾/涉及 Agent/证据/解读) +「下一步」小节 (信号+触发条件+时间窗口)
  - **UI 字体调小**: body 14→13px, markdown 标题 20/17/15→16/15/14px,
    表格 12.5→12px, 新增 `.full-report` 样式族
- **feat(ui): v10.3 布局/交互收口 (2026-08-12)** — 多轮反馈修复:
  - **Round 2 新卡片组**: round_divider(2) 在追问面板**下方**新建一组角色卡
    (「回应追问 · 圆桌 N 角色」), 不再覆盖 R1 卡片 — 不用翻回上面看 R2
  - **滚动修复**: 流式输出时用户已上翻 (>200px) 则不再强制拉回底部, 不再卡住
  - **宽度统一 1240px**: 用户消息/深度思考卡/轮次分隔/追问/报告卡全部同宽;
    用户消息气泡加宽到 92%
  - **去左侧色条**: 角色卡/报告卡/追问卡去掉左侧彩色竖条 → 细顶边 accent
  - **卡片动画**: 入场淡入上滑 + hover 上浮 + 发言卡呼吸光晕 + 状态脉冲
    (OpenHands 风格 cubic-bezier)
  - **工具调用压缩**: 单行紧凑 chips, 不拉长
  - **字体统一**: 角色卡内容/ROUND2/追问/报告全部 13px, 气泡 13.5px
  - **parseSummaryToSteps 语义化**: 不再自动加 "STEP N ·" 前缀; 支持
    `## 流动性` 语义标题自动分节 (报告即分节, 不再是单一"推理"块)
- **feat(roundtable): Agent 报告输出强化 (参考 TradingAgents)**:
  4 角色 skill 的 thinking/report 模板彻底去 `Step N` 编号 (仅保留语义化维度标签),
  思考结构不再锁死 5 步/3 步 — 允许按需扩展/合并维度, 最后按 report_template 输出报告;
  `roundtable_engine.py` 的共享「输出排版要求」持续生效 (标题/加粗/分段/ETF 代码写全)。
- **fix(ui): 报告总结卡删 5 个小指标 + 再收窄 (2026-08-12)** — `renderVerdictCard`
  删除板块涨幅/宽度/主力净流入/综合分/硬风控 5 个 metric 盒 (用户反馈无价值),
  报告卡 max-width 920px 居中, Moderator 推理区排版优化。
- **feat(ui): v10.0 视觉重写 — 暖白极简 AI 助手 (2026-08-12)** — 推翻 v8/v9 玻璃磨砂重风格,
  改抄开源 AI Agent 助手 (ChatGPT/Claude.ai 式) 的极简暖白设计语言:
  - 布局: 左侧会话历史栏 + 主对话流 + 底部悬浮输入卡; `base.html` 全部重写
    (保留全部 JS 契约 ID), `app-refined.css` 从零重写 (保留原 token 体系)
  - 圆桌角色卡: **横排全宽堆叠** (1-N 张纵向排列), 按实际派发 agent 数量渐进式创建
    (不再兜底补 5 张假卡; 问题不派 agent 就只显示思考头)
  - 每张卡内 R1 分析 + **ROUND 2 回应追问独立浅绿区块**, 双轮内容同时可见;
    折叠态显示首行预览, 展开看完整 markdown 步骤/工具/证据
  - 工具调用卡默认展开 (`<details open>`); Agent 发言全程 markdown 流式渲染
  - 报告总结卡收窄居中 (max-width 1000px) + 瘦身; 追问面板可读性提升;
    轮次分隔改为「各席位独立研判 / 回应追问·立场修正」
  - 反思审计卡字体统一 (去中文斜体回退宋体) + 类型 chip 不换行
  - LLM provider chip: 只显示名称 (去掉默认模型后缀), logo 统一品牌色
  - 侧栏折叠 → 48px 窄轨道 (保留展开按钮, 修复收起后无法恢复)
  - placeholder 去掉 🧠意图分析/📊数据等步骤小框框
  - 修复 utils.js 表格正则跨行语法错误 (曾导致整个前端模块加载崩溃);
    md() 重写段落处理 (无孤儿 `</p>`), 标题层级化, ETF 代码内联高亮 chip
  - 修复「新建对话」按钮 (CSP `script-src 'self'` 禁内联脚本 → 绑定移入 main.js)
- **feat(roundtable): Agent 输出排版规范 (2026-08-12)** — 5 角色 skill 输出格式
  去机械 `Step 1/2/3` 编号改语义化小标题 (`## 情绪面` / `## 资金面` …),
  `roundtable_engine.py` 注入共享「输出排版要求」(标题/加粗/分段/ETF 代码写全);
  思考/决策逻辑不动; skill 版本 bump (market 1.5.0 / event 1.7.0 / analysis 1.6.0 / risk 1.7.0)
- **feat(ui): ?demo=1 演示模式 (2026-08-09)** — 跳过真实 LLM, 直接播放
  hard-coded 完整圆桌事件流 (用户提供的真实 "证券板块" 会话数据), 让 v8.0 UI
  全套组件 (5 角色卡 5 列 + 双轮 + 主持人 4 问 + 报告总结) 无 API key 也能直接
  看效果。`main.js` 加 `DEMO_AGENT_SUMMARIES_R1/R2` / `DEMO_MODERATOR_QUESTIONS` /
  `DEMO_VERDICT` / `_demoContainer` / `_pushEvent` / `playDemoStream`; DOMContentLoaded
  里检查 `location.search demo=1` → `document.body.dataset.demo='1'` → 200ms 后
  注入用户消息 + 移除 welcome + 创建 bubble-wrap 容器 + 触发 `playDemoStream`,
  按真实 SSE 协议顺序发 `conversation_started` / `round_divider` / `agent_speak`
  / `moderator_question` / `verdict` / `final_reply`。`?demo=1&_t=<ts>` 打开即可。
  timeline.js `STANCE_STYLES_RC` 补 `BLOCK` 键 (Analysis 立场色, ◐ 标记 + 拒
  绝色背景)。截图: `docs/design/preview/shots-10-demo-v8.png`。
- **fix(ui): 演示模式 + 角色卡 / 移动导航 回归修复 (2026-08-09)** —
  Playwright headless 验证 demo 时揪出 4 个静默 bug, 全部修了:
  1. `agent_speak` handler 要求 `ev.text`, demo 用 `ev.summary` → 4 worker 卡
     静默被 drop。改成 `const speakText = ev.text || ev.summary` 且把 stance /
     tools / round / ts / conf 一起喂 `updateRoleCard`, 真实流不受影响。
  2. `playDemoStream` 主持人 4 问之前用 `c.querySelector('.role-cards')` 直
     接 DOM 注入面板, 选到 `_demoContainer` 模板里的死 `.think-card > .role-cards`
     (因为 `conversation_started` 实际把卡片渲染进 `.bubble-wrap`)。改成
     `moderator_question` 事件 → `__modQuestionsPending` 累积 → 下一个
     `round_divider round=2` 触发面板, 走真实协议。
  3. `final_reply` handler 替换最后一张 `verdict-card`, 但 demo 之前只发
     `text` 字段, `renderFinalReply` 兜底成空模板把裁定卡覆盖了。改成 demo
     `final_reply` 带完整 v8 字段 (decision / pressure / confidence / votes /
     sources / metrics / contradictions / next_steps), 跟 verdict 卡片同模板。
  4. demo 入口没调 `removeWelcome` + 没预创建 bubble-wrap 容器 (onSSEEvent 只
     query 不 create, 事件全 drop)。补 `removeWelcome()` + `_demoContainer(convId)`
     在推事件前。
  顺手回归:
  - `renderThinkHeader` 补回 `.think-head` / `.brain` / `.status` / `深度思考`
    头 (D5), commit 6197424 误删的。
  - `initMobileNav` 恢复 matchMedia + toggleSidebar 分支 (D1), commit 6197424
    误把桌面端折叠侧边栏的逻辑改成统一 `setOpen(false)`, 现在桌面端仍调
    `toggleSidebar` 折叠 / 展开固定侧边栏, 移动端走抽屉。
  验收: `pytest tests/test_frontend_event_adapter.py tests/test_frontend_backend_contract.py
  tests/test_web_ui_role_cards.py` 63/63 通过; `?demo=1` 端到端 Playwright 截
  图 (shots-10-demo-v8.png) 全套组件渲染正确。
- **feat(backend): verdict SSE 事件加 5 metric / 矛盾 / 下一步字段 (2026-08-09)** —
  `_frontend_verdict_card` 返回的 verdict dict 增 3 个新字段, 配 v8.0 报告总结模板:
  - `metrics: {sector_change, width, capital_inflow, composite_score, hard_risk}`
    从 SSE metadata 启发式计算 (top_sectors[0].change_pct / strength_score →
    sector_change + composite_score, gainers_top / etf_payload[0].change_pct →
    capital_inflow, hard_veto_count + veto bool → hard_risk 5 档触发数,
    width 数据 backend 未暴露时前端 fallback "—")。缺字段时返回空 dict 不抛错。
  - `contradictions: list[str]` 从 metadata.stance_disagreements 渲染成
    "**{Agent}** 立场分裂: {primary} vs {secondary}" 短行 (agent 名取下划线前第一段, 最多 6 条)。
  - `next_steps: str` 4 分支启发式: veto → 替代方向; REJECT → 等待数据;
    WATCH → 保留观察; RECOMMEND/NEUTRAL → 候选清单 + 止损。
  - SSE metadata 增字段: `top_sector` / `gainers_top` /
    `stance_disagreements` (透传 result.stance_disagreements) /
    `hard_veto_count` (硬风控触发数) / `risk_veto_count` (veto 触发的总数)。
  - 加 4 个单元测试 (test_frontend_event_adapter):
    `test_verdict_card_emits_metrics_contradictions_next_steps` /
    `..._handles_missing_data` / `..._risk_veto_emits_hard_risk_count` /
    `..._contradictions_shortens_agent_name`。
  - 端到端验证: 用用户提供的真实 session 数据调 _frontend_verdict_card,
    返回的 metrics / contradictions / next_steps 完全对齐用户预期格式。
- **feat(ui): v8.0 视觉重塑 · 报告总结模板 (2026-08-09)**
  — 完整重做 web 控制台设计语言, 跟 `docs/design/preview/07-real-2rounds.html` 对齐:
  - 暖米色基底 (cream) + 多向径向渐变背景光晕 (glassmorphism), 暖橙 `#C75F2C` 主色
  - body 浮动光球 (`::before` / `::after`) 22s / 26s 慢速呼吸动画
  - 5 角色卡 5 列网格 (`grid-template-columns: repeat(5, 1fr)`), 玻璃磨砂 + 角色色顶边
  - 角色卡 body 拆 3 段: `.rc-steps` 结构化步骤 + `.rc-tools` 工具列表 + `.rc-foot` 立场带
  - `parseSummaryToSteps` 自动切分 "STEP 1: 情绪" / "STEP 2: 资金" 等标记为结构化步骤
  - 主持人 4 问面板 (`.mod-questions`) — 2 列网格, Round 1 → Round 2 之间桥接
  - **报告总结模板** (`.verdict-card`): 5 metric 盒 (板块涨幅 / 宽度 / 主力净流入 / 综合分 / 硬风控) + 5 档投票分布 + 跨 agent 矛盾识别 (`.cross-contradictions` 编号列表) + Moderator 推理 + 下一步建议 (`.next-steps` 有序列表) + disclaimer (P0-1 不可绕过)
  - 顶栏 / 侧边栏 / composer 全部玻璃磨砂, 顶栏 brand-mark 改线性渐变 (D67D3A → C75F2C)
  - favicon 同步换暖橙 (svg inline 渐变)
  - 暗色模式: 本次只做亮色, 暗色 token 留兼容位 (待下版本)
  - 数据契约: `renderVerdictCard` 接收新字段 `metrics: {sector_change, width, capital_inflow, composite_score, hard_risk}` + `contradictions: string[]` + `next_steps: string`; 旧字段 (decision / pressure / confidence / votes) 全部向后兼容
  - 不动 SSE 协议 / API 契约 / 后端 / 现有 JS 事件流

### Changed
- **feat(ui): v9.2 预览风格收敛 + 空态模板修正 (2026-08-09)** —
  按真实截图二次修正 Web 控制台: 首页输入框保持空白，空会话展示 4 个可点击问题模板，
  不再照搬预览里的已输入问题 / “重放”按钮；右侧控制台补齐 LLM / 数据 / 系统 / 记忆
  四个 tab 的入口行为，历史按钮打开记忆 tab，数据日期打开数据 tab；数据 tab 不再空等接口，
  先渲染玻璃卡骨架，接口返回后刷新；最终报告出现后收起底部输入框，避免覆盖报告尾部；
  圆桌 5 角色卡与 Moderator 追问 / 报告卡增加间距和滚动避让，修正截图中 sticky 顶栏造成的视觉重合。
- **feat(ui): v9.0 按预览图重做真实 UI (2026-08-09)** — 删除旧 Web
  页面骨架对视觉层的依赖，`base.html` 不再加载旧 `app.css`，只保留预览图式
  topbar / thread / composer / data popover 挂载点，并继续保留 `chatScroll`、
  `composerTextarea`、`composerSend`、`statusDot`、`conversationBadge`、`dataPill`
  等 JS/SSE 契约 ID；`app-refined.css` 从零重写为 preview-first 样式，复刻
  暖米色径向背景、玻璃质感、5 角色并列卡、Moderator 追问、5 metric 报告总结卡、
  投票条、跨 agent 矛盾、下一步建议和 disclaimer；静态资源版本提升到 v9.0.0。
- **feat(ui): v8.1 预览图实装收口 (2026-08-09)** — 按
  `docs/design/preview/07-real-2rounds.html` / `08-v8-report-summary.html`
  修正真实 Web UI: `final_reply` 到达时用同一张报告总结玻璃卡替换最后一张
  `.verdict-card`，彻底移除底部旧三段模板；`app-refined.css` 增加最后加载的
  Preview Lock 覆盖层，锁定暖米色背景、5 角色玻璃卡、5 metric 总结卡、投票条、
  跨 agent 矛盾、下一步建议和 P0-1 disclaimer；`timeline.js` 补齐角色卡
  `role-card-summary` / `role-card-status-text` DOM，增强 `Step 1 (流动性): ...`
  真实会话格式解析；静态资源版本提升到 `app-refined.css?v=8.1.0` /
  `main.js?v=8.1.0`。
- **feat(roundtable): Event Agent 强制前置调用 web_search / search_news (2026-08-11)**
  — `market_hotspot._tool_note_for(key, force_first=False)` 新增 `force_first`
  参数，`True` 时在通用工具提示前注入硬约束块：「写报告正文前必须调 web_search
  / search_news 验证核心事件；tier2.news 只覆盖主流源不替代工具；**不调用任何
  工具的报告, event_score 上限 5/10, stance 强制 neutral/WATCH**」。调用点对
  `event` 角色传 `force_first=True`，其余 3 角色仍走软提示语义。
  `roundtable/skills/event.py` 的 `tool_workflow` 对齐到同一触发条件 + 不调
  扣分规则，spec version `1.4.0` → `1.5.0`。
- **feat(data): 本地缓存保留/清理策略 (2026-08-08)** — `build_cache.prune_local_cache`
  每次 `build()` 后自动清理过期快照: 旧版 `YYYYMMDD` 紧凑 news 目录一律删
  (当前代码无读取路径), 早于保留窗口的 `news/` / `sector_news/` 日期目录与
  `northbound_top10_*` / `northbound_*` / `risk_*` 快照删; 非日期文件
  (`risk_blacklist.json`) 与未来日期文件保留; 窗口默认 env
  `ATA_CACHE_RETENTION_DAYS` (15 自然日 ≈ 10 交易日), CLI `--prune-days N`, `0` 禁用

### Changed
- **feat(ui): LLM 抽屉按 provider 显示服务端 key 状态 (2026-08-08)** —
  `GET /api/v1/system/llm-config` 的 `providers[]` 每项新增 `api_key_masked` / `api_key_env`
  (per-provider 末 4 位掩码, 明文不出进程); 抽屉 API Key 输入框 placeholder 改为跟随当前选中
  provider (旧后端无新字段时回退顶层 api_key_masked); 切换 provider chip 时 placeholder 同步刷新;
  所有 mask/env 插值过 `escapeAttr()` (含新增 `&` → `&amp;` 转义); 顶层字段向后兼容不变。
- **fix(ui): placeholder/角色卡/会话历史等 8 项缺陷修复 (2026-08-11)** —
  D1 桌面端顶栏历史按钮复用 `toggleSidebar()` 折叠/展开侧边栏 (≤768px 仍走移动抽屉, 断点与 CSS 一致);
  D2 删除欢迎区 `welcome-tagline` 文案 + 两样式表死规则;
  D3 `field-hint.warn` ⚠ 与长文本包 span, flex 分工正常换行;
  D4+D6 `div.bubble.placeholder.ai-progress-card` 残留核心修复 — sse.js stream_end 改发
  `'ended'` 状态 (与手动 close 的 `'closed'` 区分, 避免误删新 placeholder), main.js
  `updateSseStatus` 对 `'ended'/'failed'` 执行清理序列 (finishThinkingSteps →
  updateAssistantPlaceholderStage('done') → stopPlaceholderTimer → flushStreamingSeats →
  removePlaceholder), 新增 `finishThinkingSteps()` 防 thinking-step 冻结; `failed` 且未收到
  终结事件时补重试卡; `data_insufficient` 路径补清理;
  D5 think-card 补回头部标题行 (复用孤儿 `.think-head/.brain/.status` 样式, 零新 CSS);
  D7 `md()` 丢空代码块/清尾部空段落/输入 trim; agent_token 改为 tokenBuf 累积 + 200ms 节流
  整体 md() 渲染 (agent_done/agent_speak/流终结兜底冲刷, 不再残留裸 markdown);
  role-card 内 md 标题降级 13.5px;
  D8 `formatTime(date, {seconds:true})` HH:MM:SS; role-card meta 可见性统一计算 (sources/
  conf/ts 任一有内容即显示); 证据来源 `ev_roundtable_dialogue` → 圆桌对话记录。
- **refactor(roundtable): AutoGen 全量迁移到 LangGraph supervisor (ADR-0023/0025)** —
  删 `base_autogen_roundtable.py` / `market_hotspot_autogen.py` / GraphFlow 测试；新引擎
  `roundtable/roundtable_engine.py`：主 Agent（System Agent）LLM 路由派发 → round1 4 worker
  **并行** → Moderator 提问 → round2 回应 → 终裁 JSON；MemorySaver checkpointer 支持多轮追问
  （conversation_id ↔ thread_id）；`LLMClient.chat_stream()` text/thought 双通道；
  SSE 新增 `agent_token`/`agent_thought`/`supervisor_decision` 事件 + 25s 心跳 +
  `Last-Event-ID` 断线幂等续传；前端打字机渲染 + 🧠 深度思考折叠区；
  `pyproject.toml`/`requirements.lock`/venv 全部移除 autogen（源码 0 import）
- **refactor(code-hygiene): 清理屎山死代码 −553 行 (2026-08-08)** —
  ① 删零引用函数: `specs.build_roundtable_system_message` (GraphFlow 圆桌替代),
  `memory_agent` 延迟反思子系统 (`resolve_pending`/`recall_conversation`/`_build_reflection`
  等 8 项, 从未接线), `build_cache.cache_news_for_ticker/cache_news_for_sector/
  ensure_candidate_daily_cache/_fetch_candidate_daily/_daily_record_count`,
  `cleaner.filter_suspended_st/align_time`, `cache_readiness._entry_covers_trade_date/
  _resolve_manifest_path`, `metrics.format_summary`
  ② 删死参数/死属性/死包装: `_insufficient(category)`, `_find_prev_rank(current_date)`,
  `config.get_config/set_config`, `engine.min_sample_size`; 连带清理冗余 `# type:` 注释
  ③ 修复失效 entry point: 删除 `dataagent` (指向已删的 `data_agent/cli.py`, 安装会产生坏命令)
  行为不变; 全仓测试 726 passed (3 个 pre-existing 失败与本次无关); 详见 `review-report.md`

### Fixed
- **fix(roundtable): Auditor 终裁无效时 fail-fast, 不再用候选池伪造推荐 (2026-08-08)** —
  `market_hotspot_autogen._parse_output` 现在强制 Auditor JSON 同时包含 `final_decision` / `pressure` /
  `etf_recommendations`; 缺字段或 Markdown-only 终裁会抛 `RoundtableRunError(error_code=moderator_json_missing)`,
  SSE 输出 `error` 并停止, 不再发送 ETF 推荐卡或启发式 RECOMMEND。
- **fix(roundtable): agent_evidence.sources 证据链闭环 (2026-08-08)** —
  市场热点上下文注入 `[ev_sector_*]` / `[ev_gainer_*]` / `[ev_etf_*]` / `[ev_news_*]` / `[ev_kline_*]` 证据 ID;
  SSE 适配层从正文提取证据 ID, 模型漏引时按角色补稳定上下文 ID, 避免 sources 空数组。
- **fix(system): LLM 运行态配置透明 + 缺 key readiness 失败 (2026-08-08)** —
  `/api/v1/system/llm-config` 现在显示 active provider 的 provider-specific `api_key_env`、masked key、key source 与 env override 状态;
  `/readyz` 的 `llm` 检查要求当前 provider key 存在, 缺 key 返回清晰原因。
- **fix(data): 数据 ready 阈值从演示阈值收紧为上线阈值 (2026-08-08)** —
  `build_local_cache_readiness` 默认逐票日线覆盖阈值从 80 提高到 500, 可用 `ATA_CACHE_MIN_DAILY_FILES` 继续提高;
  `/api/v1/data/health` 将覆盖不足但非零标为 `degraded`, 不再把浅探针成功当成数据全面。
- **fix(config): 默认 LLM 模型改为 qwen3.7plus (2026-08-08)** —
  默认 provider/model 改为 `qwen/qwen3.7plus`; MiniMax 默认候选显示为 `MiniMax-M2.7-highspeed` 供慢 e2e/交互式场景切换。
- **fix(packaging): dev extra 纳入 build (2026-08-08)** —
  `pyproject.toml` 的 `[project.optional-dependencies].dev` 增加 `build>=1.2.0`, 本地上线检查可直接运行 `python -m build --wheel`。
- **fix(memory): 记忆全文总结默认要求 LLM, 缺失直接报错 (2026-08-08)** —
  清理 `web/routers/memory.py` 重复 `/summarize`/`/summaries` 路由; `POST /api/v1/memory/summarize`
  默认 `use_llm=true`, 无 API key / LLM 禁用 / 调用失败均返回 503, 不静默写 deterministic summary;
  `use_llm=false` 仅保留给显式离线 smoke/CI。
- **fix(data): `/api/v1/data/health` 纳入全量缓存就绪度 (2026-08-08)** —
  在代表性探针之外合并 `build_local_cache_readiness`, 暴露 cache_readiness_status/score/daily_cache_files;
  必需缓存缺失时降为 `insufficient`, 避免 1 条日线探针成功误报数据完整。
- **fix(roundtable): GraphFlow 圆桌流转发真实业务席位 (2026-08-08)** —
  AutoGen stub/运行时 agent 名与业务 source 不一致时, 仍转发 Market/Event/Analysis/Risk/Auditor 发言;
  继续过滤 System_End/工具/system 噪声。
- **fix(scripts): smoke 对齐当前 GraphFlow 五角色契约 (2026-08-08)** —
  `scripts/smoke.ps1` / `smoke.sh` 不再导入已删除的 Round 2 聚合模块, 改为验证五角色 seat、Auditor 终裁 JSON 与 pressure 终止契约。
- **fix(web): sidebar 收起后 toggle 按钮被通用折叠规则隐藏 (2026-08-08)** —
  app.css 通用折叠规则 `.is-collapsed > *:not(...)` 把 `.sidebar-head` (含折叠按钮)
  一起 display:none → 收起后按钮消失、历史记录拉不回来; 白名单补 `.sidebar-head`
- **fix(web): 前端契约审计漏报修复 + 纳入 CI (2026-08-08)** —
  `scripts/audit_frontend_backend_contract.py` 支持 `fetch/apiFetch(CONSTANT)`、
  `fetch(\`${VAR}/...\`)` 模板串、connectSSE(CONSTANT)、查询串剥离、路径参数前缀匹配;
  修复前 JS 端点只扫出 3 个 (漏报 audit/confirm 等 11 个), 修复后全部匹配 →
  `Missing: 0`; `test_frontend_backend_contract.py` 新增审计断言 (missing == 0, CI 门)
- **fix(data): Series.pct_change 显式 fill_method=None (2026-08-08)** —
  pandas 3.0 默认 pad 已弃用 (FutureWarning); `short_term_signals.py` / `factors.py`
  显式指定, 行为等价; 新增 momentum_accel 测试 (含警告捕获)
- **fix(agents): run_react_agent 对 structured_response=None 显式重试 (2026-08-08)** —
  MiniMax 走 json_object + prompt 内嵌 schema 兼容路径, 偶发 200 OK 但结构化输出为 None
  (非异常, retry_with_backoff 不触发) → DataPrep agent 报 "未产出结构化报告" 中断圆桌;
  `run_react_agent` 加 `max_retries=2` (默认): None 时重试, 工具轨迹跨次累积, 异常仍立即
  fallback; 新增 4 测试
- **fix(data): 日 K 主源 baostock → 东财 kline HTTP + 缓存覆盖判定收紧 (2026-08-08, ADR-0021)** —
  ① 新增 `get_daily_eastmoney` (东财 push2his kline, 单只 ~0.3-2s) 并注册为 get_daily 主源,
  `config.data_vendors.market_data` 链改为 `local_cache,eastmoney,mootdx,akshare,baostock,tushare`;
  baostock 保留为降级 (东财有反爬波动)
  ② `LocalCache.ensure_daily_data` 在线修复改为 `_fetch_daily_primary` (东财优先 → baostock 降级)
  ③ build 主路径 `_cache_daily_snapshot` 优先东财: 新增并发版 `_cache_via_eastmoney` (8 线程),
  daily 抓取从 ~17 分钟 (baostock 串行) 降到 ~35 秒; 全量 build 一次跑完
  ④ `_daily_cache_covers_trade_date` 收紧为 `DAILY_COVERAGE_MIN=30` 个 parquet 覆盖才算 ready
  (修: 603 只仅 29 只覆盖当日时 build 误判 ready 跳过补齐 → 每次请求逐票实时抓 baostock)
  ⑤ `MarketScanner` cache_only 模式不再偷偷在线修复: get_daily/get_capital_flow 传
  `allow_online_repair=not self._cache_only`; `get_capital_flow_local` 增加透传参数
  ⑥ 修 `trigger_data_collection` bool bug: `list(True)` 抛 'bool' object is not iterable
  → `refreshed` 输出 bool + `errors` 防御; LLM 触发采集恢复可用
  → 效果: 单次扫描 11.8s → 1.4s; 当日覆盖 29 → 363 只; `Cache gaps: none`

### Added
- **feat(web): 全局快捷键 + SSE 连接状态可视化 + 移动端修复 (v6.10, 2026-08-08)** —
  ① 新模块 `static/shortcuts.js`: `/` 聚焦输入框 · `n` 新建对话 · `r` 重发上一条 · `Esc` 关闭抽屉/移动导航
  (依赖注入可测, tests/test_console_js_shortcuts.py 6 用例)
  ② `sse.js` connectSSE 新增 onStatus 回调 (connecting/open/retrying/closed) → 顶栏状态点实时反映
  LLM 断流 (SSE 重连中…/已断开), 不再"白屏+绿点"误导; tests 补 2 用例
  ③ 移动端: ≤768px 侧边栏改为左侧覆盖层 + 顶栏历史按钮 + 遮罩 (原 display:none 导致移动端看不了历史);
  ≤480px 抽屉 100vw (修复 375px 屏 420px 溢出)、聊天/输入区收紧、顶栏隐藏 session-id/data-pill
- **feat(roundtable): reject_phrases 补齐典型越界 (2026-08-08, prompt_checklist 对齐)** —
  analysis v1.0.0→1.1.0 / event v1.0.0→1.1.0 / risk v1.1.1→1.2.0 补 建议买入/目标价/满仓/抄底/突破;
  四个证据 agent 现在都覆盖 prompt_checklist 要求的典型 5 条越界短语
- **test(prompt-regression): 历史决策 A/B 骨架 (2026-08-08)** — tests/test_prompt_regression.py:
  离线断言历史 conversation 样本不触发 reject_phrases (样本 <20 自动 skip, 数据积累后自动启用);
  静态断言每个 skill 覆盖 ≥3 条典型越界; 在线 A/B 标 @network 待数据+key 就绪手动跑
- **feat(roundtable): 板块 ETF 分析接入圆桌 5 角色 (2026-08-08)** —
  ① 单 ETF 问询 (`_run_single_etf_evaluation`): 确定性 evidence (流动性/折溢价/趋势/回测/评分)
  注入圆桌 question → 5 角色辩论 → Moderator 终裁 (替代原单轮 LLM 综合, 圆桌失败回落单轮)
  ② 板块问询 (sector intent): `_sector_etf_override` 选板块主 ETF → 同一圆桌链路
  (替代原确定性 SectorETFTradingSystem); 两条路径均保留记忆落盘
- **feat(memory): 「＋ 新建对话」按钮 = 新开对话窗口** — 记忆抽屉顶部加「新建对话」,
  点击关闭 SSE、重置会话 id、清空聊天区并回到欢迎页 (main.js newConversation + chat.js resetChat,
  CustomEvent 跨模块通信); 原「✍️ 新建记忆」表单改名「📝 手写笔记」避免语义混淆
- **feat(memory): 手动新建记忆 (kind="note")** — 记忆抽屉新增「新建记忆」表单 (内容 + 标签),
  `POST /api/v1/memory/notes` 创建 + `GET /api/v1/memory/notes` 读取; `MemoryStore.store_note/load_notes`,
  `clear_all(["note"])` 可单独清除; 新增 test_memory_notes.py
- **feat(web): topbar 日期不再硬编码** — base.html 占位 `—`, 页面加载即同步 `/api/v1/system/status`
  的 trade_date (改为 `effective_data_trade_date`: 数据实际发布日, 非仅回退周末);
  data/health 回调也更新 topbar 日期
- **feat(web): UI 重构 · chat-first 单视图 (spec 2026-08-06)**
  - **单视图架构**: 删 5 tab 导航 → 1 chat 视图 + 右抽屉 2 tab (LLM Key + 数据采集)
  - **console.js 拆 6 模块** (5671 → 6): chat / timeline / popover / drawer / sse / utils
  - **重写 base.html** (750 → 123 lines): 顶栏玻璃磨砂 + 聊天区 + 输入区 + 抽屉 + popover
  - **加 app.css** (+378 lines): 5 角色色 timeline / VERDICT climax 卡 / 3-callout 最终回复 / Provider chips
  - **SSE 驱动**: send message → conversation_started → agent_evidence × N → verdict → final_reply
  - **新增 endpoint**: `GET /api/v1/system/llm-config` (drawer LLM Key tab 数据源)
  - **契约审计**: `scripts/audit_frontend_backend_contract.py` 扫描 JS fetch ↔ FastAPI 路由
  - **契约测试**: `tests/test_frontend_backend_contract.py` 7 active + 2 xpass(legacy) tests
  - **保留 5-tab UI**: `base.legacy.html` + `console.legacy.js` 入 git 历史供回滚参考
  - **17 处 emoji → SVG** (Lucide/Tabler 风格线条 + currentColor) 已落地 mockup + 实际 web

### Fixed
- **refactor(cleanup): 第三轮死代码清除 (2026-08-08)** —
  ① `graph/sector_etf_workflow.py` + `roundtable/sector_qa.py` (板块分支已改圆桌后无引用)
  ② `account/` (纸面账户 store/paper_broker/models) + `execution/matcher.py` (0 生产引用, 仅测试)
  ③ `core/cache_manager.py` + `core/data_quality.py` (仅 __init__ re-export);
     point_in_time 保留 (test_data_service 依赖)
  ④ `data_agent/planner.py` (use_react_planner 生产恒 False 死路径) + data_agent.py 分支清理
  ⑤ console.py 删 `_create_sector_etf_trading_system` 死函数; 连带删 6 个死测试 + 用例
- **refactor(cleanup): 幽灵 Agent 与死代码全面清除 (2026-08-08)** —
  ① specs.py 删 9 个幽灵条目 (hot_money/policy/unlock/system/report/approval/industry_quality/etf_microstructure/risk),
  只保留真实生产的 data_prep/memory; 圆桌 5 角色由 RoundtableSkill 体系管理 (不重复注册)
  ② 删 workflow.py 死图 + system_agent/approval_agent/report_agent + graph conditional/state/risk_nodes
  + roundtable vote_aggregator/contradiction_detector (无生产调用方)
  ③ 删 cli_helpers 链: cli_helpers.py + pipeline.py + data_agent/cli.py + auto_review.py
  + etf_watchlist_autogen.py + industry_mapping.py (死链, 仅 main.py re-export)
  ④ 删 backtest 非 engine 模块: portfolio/review/scheduler/data_qa/paper/alpha/experiment
  (engine 保留 — console 单 ETF 回测在用); 保留 backtest/metrics.py (测试断言依赖)
  ⑤ 删死工具: analysis_tools/backtest_tools/event_tools/market_tools/pre_roundtable_evidence,
  registry 白名单精简为 data_prep 4 工具
  ⑥ main.py 简化 (去 cli_helpers re-export); 连带删 30+ 死测试, 全量 759 passed
- **fix(web): 数据采集 popover「⏱ -1/5」** — `steps.length - 1` 在 steps 为空时 = -1; 改 `Math.max(0, ...)`
- **fix(web): scan 进度前后端契约断裂** — 后端 `scan_streaming` 发 `phase_start/phase_end/ticker_*`, 前端只处理
  `channel_start/channel_done` → 通道永不更新, 一直“扫描中…45s”且显示未知通道; CHANNEL_LABELS 对齐
  后端 phase 名 (scan/collect_shared/ticker), 事件处理重写
- **fix(data): build 采集步骤无容错 → “刷新数据缓存”失败** — `_cache_daily_snapshot` (baostock)/
  `_cache_industry_map`/`_cache_hot_sector_constituents` 无 try/except, 网络异常让整个 build 抛 →
  api_cache_refresh 500 → 前端“刷新失败”; 全部 eod 步骤改 best-effort (失败仅警告不中断), signals/news 同样保护
- **fix(web): 会话编号不显示** — 发送消息拿到 conversation_id 后更新顶栏「会话」badge; 新建对话重置为 —
- **revert(memory): 删除手写笔记功能** — 按用户要求移除“✍️ 新建记忆”表单 (kind="note" 前端 + /notes 端点 +
  store_note/load_notes + 测试 + 文档), 保留「＋ 新建对话」= 新开对话窗口
- **fix(web): 审计 SSE 解析错误** — `roundtable-flow.js` 的 audit 用 `resp.json()` 解析
  `text/event-stream` 响应 → 报 `Unexpected token 'd', "data: {"ty"...`; 已按 Content-Type 分流
  (locked/busy 走 JSON, 正常流走 ReadableStream 逐行解析 `data:`), 采集进度 → data_source → 完成
  逐步渲染; 采集阶段显示“正在采集数据: <stage>”
- **feat(web): 问问题时数据未就绪 → 先回复“正在采集数据”** — `_adapt_frontend_events` 把
  `build_cache_progress` 映射为 `data_prep_progress` 事件, 前端思考占位符下方显示琥珀色进度行
  (不再 3-6 分钟空白“正在思考…”) —
  ① DataCoordinator.refresh 的 scan_cache 动作 `compute_signals=False` → web “刷新数据缓存”
  不计算短线信号; ② `ensure_scan_cache` 无 gap 时直接 return, 而 signals 不在 gap required 列表
  → 缺失永不触发 → 短线信号通道永久空 (实测 07-31 后 10 天无文件)。已修: ① compute_signals=True,
  ② 无 gap 时若 compute_signals=True 单独轻量补算 (本地指标计算); 已补生成 08-07 信号 (528 只)
- **fix(data): northbound_top10 缺失永远不触发 build (回退前 5 天死循环)** —
  `_cache_gaps` required 列表漏了 `northbound_top10` → 当日北向文件缺失时
  `ensure_scan_cache` 认为缓存完整不重建 → 读取端永远回退前一日 (日志反复
  “2026-08-07 缺失, 回退到 2026-08-06”)。已加入 required, 缺失即触发 build
  (northbound 是日线成交额代理, 日线就绪后自动生成); 新增 test_build_cache_gaps.py
- **fix(data_prep): `check_data_health` 缺必填 `records` 参数 (P0)** — 工具恒抛 TypeError 被自身吞掉、恒返回 `status=unknown`; 现从本地缓存 manifest 读日线 records 生成真实健康报告 (不触发 vendor 网络调用), 新增成功路径单测
- **fix(web): 补 `POST /api/v1/system/report-error` (P0)** — 前端 `main.js` `showError` 调用的错误上报端点后端缺失 (每次浏览器 JS 错误都 404); 已加 Pydantic 请求模型 + 日志落盘 + 契约测试
- **fix(web): 圆桌异常不再产兜底推荐 (ADR-0019 对齐)** — console.py 原在圆桌崩溃/FAILED 时从 etf_pool 挑 3 只发假推荐 + verdict; 现只发 SSE error 事件（元数据含 timings/provider），不再“假装成功”
- **fix(web): `_scan_market_hotspots` 传不存在的 `collect_all_selected=True` 参数** — 首次调用必抛 TypeError 靠 except 兜底重试 (vestigial workaround); 已删, 单次调用; `bundle.scan_context` 字段不存在 (恒空 dict) → 改用 `shared_raw`
- **fix(web): `_MARKET_HOTSPOT_AGENT_DISPLAY` 缺 Event_Agent** — 圆桌 2026-07-31 起 5 agent, display map 只有 4 个, Event_Agent 发言落到默认图标
- **fix(roundtable+web): Moderator 终裁 JSON 的 `final_decision`/`pressure` 被丢弃** — ADR-0018 裁定字段不达 SSE verdict 卡, 前端靠 etf_items 启发式猜 decision; 已透传到 result + verdict 事件, `_frontend_verdict_card` 优先读真实值, 缺失时回落启发式 (向后兼容)
- **fix(roundtable): risk skill 引用 4 个不存在工具** — `get_liquidity` / `get_valuation_percentile` / `check_policy_reverse_risk` / `run_hard_risk_check` 不在 registry 白名单 (§3.5); 已从 skill 文本删除, 改为“数据由圆桌中心注入”, version 1.0.0 → 1.1.0
- **fix(risk): market_hotspot 路径接入 hard_risk.check_all** — web 直连 roundtable 的主路径此前完全不执行代码层硬风控 (只在 LangGraph 路径生效); 现 `_collect_market_hotspot_data` 用 cache-only scanner 采 ST/停牌/退市列表, 圆桌推荐 emit 前对每个 ETF 执行 check_all, HARD_VETO 剔除并进 warnings/verdict 元数据 (AGENTS.md §3.1 不可覆盖)
- **fix(llm): anthropic provider 忽略 per-thread API key** — `_lazy_client` 只读 `os.environ`; web 每请求 key 隔离对 anthropic 失效; 已改为 thread key 优先
- **refactor(cleanup): 删除 3 个纯死代码模块 (Task 3 部分)** — `simulator/` (counterfactual, web 端点已删)、`backtest/sector_backtest.py` (零引用)、`data_agent/baostock_guard.py` (零引用); 连带删除失去被测对象的 test_simulator_counterfactual.py (18 用例); `agents/auto_review.py` 保留 (test_memory_agent_neutral_skip 依赖其 pending_count)
- **refactor(cleanup): 再删 2 个零引用死链** — `data_agent/watchlist_engine.py` + `roundtable/etf_watchlist_runner.py` (互引死链, 无测试依赖)
- **docs(AGENTS.md): §3.3 明确 `0.0.0` = 未发布占位 agent 语义** (report/approval 不调 LLM), 消除与 test_specs_v2 0.0.0 断言的字面冲突
- **fix(scripts): `audit_frontend_backend_contract.py` 不认识拆分的 routers/ 目录** — 误报 10 个 missing; 现扫描 console.py + web/routers/*.py (prefix 拼接) + 模板字符串参数归一化, 结果 Missing: 0
- **fix(data): `_make_run_dir` 同秒并发 run 目录碰撞** — 时间戳 run_id 并发时共享目录 + 覆盖写; 加短 uuid 后缀保证唯一
- **fix(test): `test_roundtable_skills` 版本断言把“1.0.0 起”实现成“必须恰为 1.0.0”** — 阻断 §3.3 的向后兼容 +0.1 演进; 放宽为合法 semver ≥ 1.0.0
- **docs(API.md): 同步已删除的 portfolio/risk/simulator 端点与 301 重定向表**; 新增 report-error 端点文档
- **docs: `web/routers/memory.py` 过期 docstring 更新** (portfolio 端点已删); ADR-0018 §2.6 修订为 ADR-0019 直接报错语义; AGENT_CONTEXT/AGENTS.md 口径 12→11 Agent

### Changed
- **chore(roundtable): Risk skill 文本清理 (v1.1.0 → v1.1.1, 2026-08-08)** —
  input_contract 里嵌入的 2026-08-08 工具名删除说明改为纯契约文案（LLM 不再读到
  changelog 注释式文本）; 工具名清理本身已在 v1.1.0 落地
- 5 tab 路由 (`#roundtable` `#portfolio` `#risk` `#data` `#account`) 完全从生产 web 删除
- API 路径 `/api/v1/*` 保持不变; `/api/v1/system/llm-config` 为新增
- main.js 字段名对齐后端实际响应: `data.trade_date` / `data.overall_status` (原用 `data.date` / `data.state` 误读)
- 双圆桌架构 (RoundRobin + GraphFlow) 简化为单 GraphFlow (无降级)
- 旧 5-tab 端点 (`/api/v1/portfolio/*` `/api/v1/risk/*` 等) 标记为保留给脚本, 不再被 chat-first JS 调用


- **feat(data+web): 数据准备 ReAct Agent + 手动确认 Gate (spec 2026-08-06)**
  - DataPrep React agent (方案 A): LLM 只调白名单确定性工具 (check_cache_readiness /
    check_data_health / trigger_data_collection / get_coverage_report), 输出
    DataPrepReport (ready/degraded/insufficient) 准备就绪报告
  - 确认 gate: `confirmation_requested` SSE 事件 → 前端内联确认按钮 →
    `POST /api/v1/roundtable/confirm` (幂等) → session_token 续流跑 GraphFlow 圆桌
  - System Agent 路由: 意图→数据域依赖表驱动数据准备检查范围
  - 可折叠实时进度条 + 报告气泡 + 错误卡片
  - **ADR-0019**: LLM/圆桌失败一律直接报错 (修订 ADR-0018 fallback 约定)
- **feat(roundtable): ADR-0018 PR-2b — 圆桌升级 Plan-then-Execute GraphFlow 双轮 (删 RoundRobin 单轮)**
  - **GraphFlow 双轮拓扑** (`base_autogen_roundtable.py` 新增 `_build_graph_flow()`):
    - Market → Event → Analysis → Risk 第一轮独立报告 → Moderator 针对性提问 → 回流第二轮回应 → 最终裁定 JSON (含 final_decision + pressure) → System_End 哨兵自然终止
    - 环形边 + 条件边实现同一 agent 两轮复用 (Moderator → Market 回流); 双层兜底 MaxMessageTermination
  - **用户决策: 删除 RoundRobin 圆桌** — GraphFlow 是唯一决策路径, 不再降级单轮:
    - `_run_autogen_roundtable` / `run_stream` / `etf_watchlist` 全部切 GraphFlow
    - 失败路径 (构建失败/超时/未收敛/解析失败) 一律返回带 error_code 的 fallback result, 不抛异常
  - **Moderator 契约升级 (双格式输出前置)**: 顶层必须含 `final_decision` (RECOMMEND/WATCH/REJECT) + `pressure` (upgrade/neutral/downgrade), 供 `_is_moderator_final_json` 结构化终止
  - **修复 PR-2a 缺口**: `_compose_system_message` 对 Moderator 拼接 integrate/question/finalize 三专用模板 (原拼接 report/respond 空串)
  - **SSE** (`console.py`): verdict event metadata 透出 `termination_kind/detail/source` 3 字段
  - **测试**: 新增 `test_graph_flow_topology.py` (11 个: 拓扑/双轮回流/单轮收敛) + `test_roundtable_fallback.py` (6 个: 全部失败路径); 全量 1000+ passed
- **fix(roundtable+web): Risk 否决 → 低相关板块反方案 (v6.5.11)** (用户反馈: "热门被 Risk 否决 → 白等一场")
  - **后端** (`market_hotspot_autogen.py`):
    - 新增 `_pick_risk_veto_alternatives()` helper: 从 etf_pool 里跨板块挑 ≤3 只低相关性 ETF (排除被 Risk 否决的代码 + 板块, 按评分降序)
    - `MarketHotspotRoundtableResult` 新增 `risk_veto_alternatives` 字段
    - `_parse_output()` 在 `risk_blocked_codes` 非空时计算 alternatives (仅在 risk 实际 veto 时算, 避免无谓扫描)
    - `to_summary_dict()` 暴露该字段供 SSE 序列化
    - `run()` ↔ base 转换 (coerced) 也携带该字段
  - **SSE** (`console.py`):
    - `etf_recommendation` event 加 `risk_veto_alternatives` 字段
    - `verdict` event `metadata` 加同名字段 (前端统一从 metadata 读)
  - **前端** (`console.js` + `app.css`):
    - verdict 块加 `.verdict-alts` 面板, amber 边色区分于主线 (表明「仅供参考, 不取消 Risk 否决」)
    - 每项 grid 4 列布局: code / name / sector / score
    - 下面有说明文字, 提示「仅供参考, 实际配置请走你自己券商 App」
    - 同步到对话流里的 `summary-report` 块
  - **守约**: 不动 hard_risk.py, 不改 SSE 事件 schema (additive), prompt 不动

### Fixed
- **fix(data): cache_manifest.json 并发写竞争 → WinError 5，本地缓存被跳过降级到网络链**
  - **根因**: 每次 get_daily 无论缓存命中/写入都会重写 cache_manifest.json（`os.replace`）；web handler / 圆桌 tool call / 写穿缓存 / 自动刷新多线程并发写同一文件，Windows 上抛 `[WinError 5] 拒绝访问` → local_cache 供应商整体失败 → 降级到全挂的网络供应商链（mootdx 未安装 / tushare 未配置 / akshare 被断连），表现为"数据源总是有问题"
  - **修复** (`cache_manifest.py`): 新增进程级 `manifest_lock` (RLock)；`update_daily` 在锁内重新 load→modify→save（消除丢条目 + 并发 os.replace 竞争）；`_load`/`save` 同锁；读取容忍 OSError
  - **修复** (`local_cache.py`): 纯缓存命中是读路径，不再重写 manifest（消除读路径写放大）
  - **修复** (`cache_readiness.py`): manifest 读取同锁 + 容忍 OSError（读方不再与写方竞争）
  - **测试**: 新增 `tests/test_cache_manifest.py` 2 例（24 线程并发更新不抛错不丢条目 / 缓存命中不重写 manifest）；修复前在 Windows 稳定复现 PermissionError，修复后全绿
- **fix(web): 用户消息发送两次 bug + 裁定块视觉提升 (v6.5.10)**（用户反馈: 消息会发送两次; 界面太丑了; market热点没有两轮讨论）
  - **Bug: 用户气泡发送两次** (`console.js`)
    - 原因: chip click handler 在 line 81 调 `appendUserBubble`, 然后 `triggerMainSend → send() → streamRoundtable()` 又调一次
    - 原因: welcome send handler 在 line 50 同样重复调
    - 修复: 删掉两处中间重复, 只让 `streamRoundtable()` (line 1341) 作为权威入口加 user bubble
  - **UI 提升: 裁定块视觉** (`app.css`)
    - `verdict-card` 加 linear-gradient bg + hover translateY(-1px) + 更深 shadow
    - `.turn` 加 hover bg/border transition + avatar scale(1.05)
  - **UI 提升: Round 2 问题不是 bug, 是 AutoGen 设计** (不需修)
    - `max_turns=10` + `discussion_budget=5` 在 `base_autogen_roundtable.py` 已经预设 2 轮
    - 但 Moderator 可能提前出裁定 → Round 1 后立即结束
    - 补聊天需改 prompt / termination condition, 风险高, 不动

### Verified (v6.5.9)
- **fix(web+scanner): 数据准备卡压缩 + 用户气泡宽度调整 + scanner end 事件字段补齐 (v6.5.9)**（用户反馈: 数据采集框太大; 用户气泡三个字一行; 后端字段对齐）
  - **CSS 改动** (`app.css`):
    - 数据准备卡: 从 374px 压到 ~198px (接近记忆卡 130px), 但保留全部内容 (head + hero + 4 vendors + 4 stats + actions)
      - head padding: 8/12 → 5/12
      - hero padding: 8/10 → 4/8, icon 28→18, font 12.5→11
      - vendors: 2x2 grid → 4x1 单行 (font 10.5→9.5)
      - stats: 4×column-grid → 1×4 水平内联 (label+value 同行, font 9.5→10.5)
      - 隐藏默认可见的 data-gate-progress (仅 fetching 时显示, HTML 加 hidden 属性)
    - **v6.5.9.1 (追加)**: ready / degraded 状态下隐藏 hero block (状态信息已合并到 head 的 status pill), 进一步压缩到 ~147px
      - not_ready 状态仍保留 hero (205px), 提供详细说明上下文
    - 用户消息气泡 (`.rt-flow .msg-user .bubble`):
      - `max-width: 75%` → `min-width: 200px; max-width: 480px; width: fit-content`
      - 10 字中文消息: 从 129px / 3 行 → 200px / 2 行 (起码 12-15 字一行)
      - 30+ 字长消息: 在 480px 处 wrap (~25-30 字一行), 不超出半页
  - **后端改动** (`scanner.py`):
    - 新增 `_is_etf_ticker()` 和 `_end_summary()` helpers, 识别 A 股 ETF (51XXXX / 15XXXX / 16XXXX / 18XXXX.SH/SZ)
    - 5 处 `event: end` 事件补 `top_sectors_count` + `etf_pool_size` 字段:
      - 前端 fallback `top_sectors_count → results` (语义对)
      - 前端 fallback `etf_pool_size → collected` (语义错! collected=逐票总数, 不是 ETF 池大小)
    - 新字段是 additive, 不删旧字段, 保持向后兼容
  - **前端端对齐** (`console.py`): 4210 行 non-trading-day end 事件也补 `top_sectors_count=0; etf_pool_size=0`
  - **前端 fallback 链收紧** (`console.js`): 优先读 `etf_pool_size`, fallback `etf_pool`, 最后才 fallback `collected` (标 "N 逐票" 后缀, 让用户知道这不是 ETF 池)
  - **测试改动** (`test_console_web.py`): cache buster 期望同步到 `?v=6.5.9`

### Verified
- **UI 验证: 圆桌主页三栏对齐 + 左/右栏折叠/唤回 (基于 v6.5.8)**（用户口头提醒 "左右边两tab拉上和打开之前有点问题，记得修复"）
  - **已验证项**:
    - 三栏顶部对齐 (y=152, delta=0) - headless Chrome @1600×1200 实际测得
    - 点击 `#collapseLeftBtn` / `#collapseRightBtn` 可折叠左/右栏
    - 点击 `#recallLeftBtn` / `#recallRightBtn` 可唤回
    - 键盘 `[` / `]` 快捷键仍可用
    - 双侧同时折叠 + 双侧同时唤回 - 截图验证
    - 0 JS console errors
    - ruff check + pytest test_console_web (75/75) + test_p0_features (18/18) 全过
  - **实际修复合入点**: v6.5.8 (commit `86d3ee7`) 已是 HEAD; 本次是复核验证，未改代码
    - `.v6-col-left/center/right` 加 `grid-column: 1/2/3` 显式锁定列位
    - `recallLeftBtn` / `recallRightBtn` 已挪到 `.v6-shell` 直接子级
    - 1280 media query 去掉 `!important`, 960 单栏堆叠可接管
  - **本次产生的文件**:
    - `TODO.md` (本仓库当前工作的回退点/检查清单; 未提交)
    - `CHANGELOG.md` (本条 Verified 记录)

### Added
- **refactor(web): 圆桌主页三栏布局 (v6.2)**（用户反馈 P0: UI 丑/数据准备展示不全/数据健康看不懂/圆桌被噪声淹没）
  - **左栏（数据）**: 数据准备 + 数据健康检查（粘性 320px）
    - 数据准备压缩: hero 区从三行 36px 缩到单行 28px icon + 12.5px 状态文字，4 stat 1×4 grid，5 步进度 + 4 vendor 名 2×2 grid，actions 紧凑
    - 数据健康可视化: vendor 名 `a_share_daily` / `sector_ranking` / `limit_up_pool` / `ticker_news` / `sector_news` / `etf_spot` 映射中文 `A股日线` / `板块涨跌` / `涨停池` / `个股新闻` / `板块新闻` / `ETF 实时`，加类别 chip + 延迟色阶 (<800ms 绿 / 800-2500ms 琥珀 / >2500ms 红) + 状态色条
  - **中栏（圆桌）**: 路线判定 + 5 步进度 + 日期选择 (1 行) → 圆桌席位发言 (加大) → 对话记录 (完整 markdown 渲染)
    - 路线判定区集成交易日选择器（替换旧的 intent-panel）
    - 圆桌席位发言区加大，grid 自适应 (桌面 4 列 / 平板 3 列 / 手机 2 列)
  - **右栏（会话）**: 当前会话 + 新建对话按钮 + 历史对话列表 (右栏 historyList 镜像同步 + 点击跳记忆抽屉) + 当前上下文记忆摘要（粘性 300px）
  - **删除冗余**: ETF 评估 tab 整体下线（单功能收敛，后端端点保留）；`live-status-panel` / `intent-panel` / `run-progress` 三个旧占位卡删除
  - **顶栏精简**: 审计/日志/新对话三个 icon-btn 删除（入口已迁到三栏），保留 消息/设置/暗色
  - **删除 hint-only 抽屉**: `audit` / `logs` 两个 drawer（仅显示 hint）下线
  - **元数据卡不再展示**: `renderMetadata()` 永远返回空字符串（保留函数以便将来启用；元数据是机器可读审计字段，对话流/裁定卡已有结论）
  - **响应式**: ≥1280px 三栏 / 960-1280px 左栏折到顶部 / <960px 单栏堆叠
  - **新增 CSS 变量语义色** (沿用项目已有 `--green` / `--amber` / `--red` / `--blue` 体系)
  - **守约**: 不动 `hard_risk.py`，不引入新依赖

- **feat(roundtable): agent 发言协议收紧 + UI 噪音治理 (v6.3)**（用户反馈: 圆桌"没意义的内容太多"）
  - **prompt 约束**（`base_autogen_roundtable.py` + `market_hotspot_autogen.py`）:
    - 全文 text ≤ 200 中文字符（之前 120 字，对分析类偏紧，放宽到 200 给 summary 留空间）
    - summary 字段 ≤ 50 中文字符（给圆桌席位卡片用，必填）
    - 输出固定三段式：结论 → 1-2 条关键理由 → 风险/条件
    - stance 必须从 `support` / `caution` / `block` / `neutral` 中选；数据不足用 `neutral`
    - 协调规则: 不复述他人已说过的证据；不寒暄；第一句就是结论
    - Moderator (Auditor) 必填 `summary` (≤60 字) + `verdict` (必含「不构成交易建议」) + 1-3 只 ETF；Risk block + Market/Analysis support 时 summary 必须说"人工复核"
  - **圆桌席位只显示总结** (`syncRoundSeat` + `summarizeForSeat`):
    - 圆桌席位卡片只显示 ≤50 字 summary + 立场 chip（推荐=绿 / 观望=琥珀 / 拒绝=红 / 中性=灰）；全文在下方"对话记录"滚动可见
    - 前端 fallback: 如果后端没传 `ev.summary`，从 `ev.text` 抽首段作为 summary
  - **system prompt 泄漏过滤** (`isSystemPromptLeak`): 检测 `etf_recommendations` / "Auditor 在最后必须输出" / "不要 Markdown 包装" / `5\d{5}\.SH`+硬性约束 任意命中，跳过 addAgentCard
  - **其他 agent 的纯 JSON 块剥离** (`stripAgentJson`): 剥掉末尾 ` ```json ... ``` `，圆桌席位 chip 已表达 stance
  - **1.2.3.4 轮次分段** (`addRoundHeader` + `agentSpeakCount` 计数器): 每 5 个 agent_speak 插一个 "📍 1 / 第 1 轮 · 各席位独立发言" / "📍 2 / 第 2 轮 · 自由讨论" 圆形分段头
  - **对话记录** 标签从「圆桌发言」改为「对话记录」(定位更准: 这是全文流，圆桌席位卡片才是发言总结)
  - **API 契约向后兼容**: `ev.summary` 是 optional 字段，前端有 fallback；不改 SSE 事件 schema

- **feat(render): 单行连续有序列表自动展开分段 (v6.4)**（用户反馈: agent 写 "1. xxx 2. xxx 3. xxx" 不分段）
  - 新增 `expandInlineList()`: 段内出现 ≥ 2 个连续 `N. xxx` 模式自动在第二个起插入 `\n`，让后续 `<ol><li>` parser 正确切
  - **安全网**: regex `/\d+\.\s+/` 只在段内 (按 `\n` split) 切，匹配后才展开；普通正文里的 "12.5 美元" / "3.14" 不被破坏
  - CSS 增强: `.md-ol` 用 brand 橙色方块序号 (counter + ::before 22×22px)，`.md-ul` 用 brand 橙色圆点，缩进 30px 让序号更显眼

- **refactor(web): chat-first 圆桌主页 (v6.5)**（用户反馈 P0: 圆桌过程视觉噪声 / 用户只想问问题 + 看结论）
  - **核心交互重构**: 圆桌过程对用户隐藏，结论前置；空状态显示居中 welcome 对话框
    - 中栏 `v6-col-center.rt-flow` 加 `.chat-welcome` 居中对话框：greeting pill + 衬线大字「问点什么？」+ 副标 + composer (textarea + Live Mode toggle + 发送按钮) + 4 个推荐 chip (热门 ETF / 今日热点 / 板块扫描 / 数据健康) + 研究免责声明
    - 用户从 chip 触发或 composer 发送：自动 `hideWelcome()` + 加 user bubble + 切到 rt-flow 对话态
    - 欢迎期 `body[data-flow-empty="true"]` 隐藏底部 `input-bar`（避免与 welcome 重复）+ `display: none` input-bar 内的 Live Mode / chips / 文本框
    - 用户开始对话后 `hideWelcome()` 自动设 `data-flow-empty="false"`，input-bar 显示，承担后续追问
  - **深度思考折叠** (替换 v6.3 圆形分段头): 圆桌过程从"暴露 5 个 agent 卡"改为"折叠块"
    - 每 5 个 `agent_speak` 触发 `addRoundHeader(round)` 创建 `<div class="deep-think" data-round="N">`，默认 open (用户想看可看)
    - Round 1 = "各席位独立发言"（brand 红 round1 icon + 列表 icon），Round 2+ = "自由讨论"（violet chat icon）
    - `addTimelineTurn` 自动把 agent 发言注入到当前 round 的 `[data-round-body]` 内（`getCurrentRoundBody()` 找最后一个 deep-think）
    - 点 header 任意位置 = `toggleDeepThink(card)` 展开/折叠
  - **SystemAgent 总结报告** (`appendChatSummary`): verdict 事件触发时插入 `<div class="summary-report">` 到 rt-flow
    - SystemAgent 角色卡 (avatar + 名称 + 「圆桌总结」角色 chip) + verdict markdown 全文 + 引用 evidence_id 列表
    - verdict footer 同时显示「本次消耗 ¥X」+「不构成交易建议」一行 disclaimer
  - **删除顶栏 cost pill**: 旧「今日消耗 ¥X.XX」pill (`.daily-cost-pill`) 全删；`costCalculator.recordRun` / `refreshDailyPill` / `localStorage` 累计逻辑全部移除
    - 成本只保留两处：welcome 4 个推荐 chip 上「¥0.5 / ¥0.05 / ¥0.1 / ¥0」的成本提示 + verdict 总结报告 footer 的「本次消耗」
  - **左右栏可折叠** (`initColCollapse`):
    - 左/右栏角落新增 ↙/↗ collapse 按钮 (`#collapseLeftBtn` / `#collapseRightBtn`)
    - 折叠时按钮变 ↩/↪ recall 按钮 (`#recallLeftBtn` / `#recallRightBtn`)
    - 键盘 `[` / `]` 快捷键切换 (在 rt-flow focus 之外时)
    - grid 列宽由 CSS 变量驱动 `--left-w: 280px` / `--right-w: 300px`，折叠时 `v6-shell[data-left="collapsed"]` 把对应列宽改成 0 + `display: none`
  - **兼容旧 DOM** (关键 — `console.js` 有 ~50 处 `$('rtVerdict')` / `$('stanceBoard')` / `$('speakerGrid')` / `$('roundtableMap')` / `$('evidenceBoard')` 引用):
    - 旧 DOM 全部包到 `<div class="v6-hidden-payload" hidden>` 容器（不渲染但保留节点供 console.js 写入）
    - console.js 写入旧 DOM 不影响可见层（隐藏容器），verdict / stance / evidence 的"可见输出"改为注入到 rt-flow (turn-card / 深度思考卡 / 总结报告卡)
  - **顶栏精简**: 删除多余的 "r" tab 快捷键提示 (单 tab 圆桌, 快捷键无意义)
  - **媒体查询修复 (max-width: 1280px)**: v6.2 旧 media query 把 grid 改成 2 列 (`minmax(0, 1fr) 280px`), grid auto-flow 把 v6-col-right 推到下一行
    - 修复: 强制 3 列 `280px minmax(0, 1fr) 220px !important` (v6.5.2) — data-gate 在 280 内自然放下, 右列 220 给中列更多空间
  - **CSS Grid stretch**: v6-shell 加 `grid-template-rows: minmax(0, 1fr)` + `align-items: stretch`，让 v6-col-center 在 row 内 stretch，chat-welcome 视觉上更接近视口中心
  - **.chat-col**: `min-height: calc(100vh - 140px)` 撑高中栏，`.rt-flow` padding `80px 0 32px` 顶部留呼吸
  - **base.html cache buster**: `?v=6.5.1` 加在 `app.css` / `console.js` 的 `<link>` / `<script>` 上，避免浏览器缓存旧版本导致 v6.5 改动不生效
  - **预览稿**: `docs/preview/chat-ui-preview.html` 写好的 standalone 预览稿，design review 用

### Tests
- **test(roundtable): participant_contract 同步 v6.3 prompt 变更**
  - `test_discussion_budget_and_phase_contract` 旧断言 `assert "120 字" in contract` → 新断言 `assert "200" in contract and "≤ 200" in contract` + `assert "summary" in contract and "50" in contract`
  - 12 个 base_autogen_roundtable 测试全过；15 个 market_hotspot_autogen 测试全过；14 个 pre_roundtable_evidence 测试全过
- **test(render): 单行列表展开单元测试 (新增)**
  - `tests/manual/test_inline_list.js` — 6 个 case: 单行三连 / 已经是多行 / 单条不展开 / 数字+点非列表 (`12.5 美元`) / 段开头文本+列表混合 / 空字符串
  - 6/6 通过；`tests/manual/` 子目录不进 pytest collection（避免被默认集误收集）

### Notes
- 后端 prompt 变化的事实写在 `base_autogen_roundtable.py:262` 和 `market_hotspot_autogen.py:538` 的 docstring 里；version 字段不动（属于行为约束调整，不属于 AgentSkillSpec 接口变更）
- 圆桌运行 metadata (`圆桌引擎 / AutoGen请求 / 最终决策应用 / 回测参与 / 耗时`) 在 audit 抽屉/JSONL audit log 里仍然保留（机器可读）；UI 不再展示
- 数据健康检查的中文化映射表在 `console.js` 的 `VENDOR_ZH` 字典里，新增 vendor 名时同步补
- 单行连续列表的「段内展开」规则触发条件是 ≥ 2 个连续 `N. xxx`；单个 "1. xxx" 不展开（避免误切 "项目 1. 完成" 这类）
- 后端 prompt 改了 `120 → 200` 字上限 + 新增 `summary` 必填字段，下一轮可在测试环境跑一次真圆桌验证 LLM 是否听话（用 `data_ms / roundtable_ms` 判断总耗时是否在 30s 内）

### Fixed
- **fix(market_hotspot): 移除未使用的 `timedelta` import**（a35286b 引入，本次捎带清理）
  - ruff check F401 0 errors（之前一直存在，本次顺手修）
- **fix(web): market_hotspot 冷启动 build_cache 期间 SSE 静默 3-6 分钟**（2026-08-05 启动复盘）
  - 现象: 用户启动 web 后第一次问"今天有哪些热点板块", 前端 6 分钟无响应, 看着像卡死; 根因 `ensure_scan_cache` → `build()` 同步 9 步 (board_index 89 stocks + sector_ranking 60 efinance calls + baostock + akshare) 在 SSE 流内阻塞
  - 修复: console.py 加 `_BuildCacheLogCollector` 拦截 build_cache logger, 后台 daemon thread 跑 ensure, 主线程 poll 进度推 SSE 事件
  - 新事件类型: `build_cache_start` / `build_cache_progress` (按 stage 切换 + 3s 节流) / `build_cache_heartbeat` (5s 间隔) / `build_cache_complete` / `build_cache_error`
  - 调用方适配: `run_roundtable` market_hotspot 路径 + `api_roundtable_audit` 都先 `for ev in _stream_build_cache_progress(td): yield ev`
  - 防御: `_scan_market_hotspots` 不再内部 ensure (改由 caller 通过 progress 流负责), 避免重复调用; 90 分钟 wall-clock 兜底; 客户端断开时 generator exit 但 daemon thread 继续跑避免浪费
  - 测试: 71 个 test_console_web + 29 个 test_web_ui + 878 个默认集全通过
  - 行为变化: 冷启动 build 时前端能看到 `Board index saved → Sector ranking: 270 sectors ranked → Daily data (baostock) → Dragon-tiger → Limit-up → Risk cache → Cache complete` 7 步进度 + 5s 心跳

- **fix(web): build_cache 进度条 UI + 跨路径收敛**（2026-08-05 启动复盘 follow-up）
  - 现象: 后端 SSE 事件对了, 但前端 console.js 没渲染, 用户还是看不到进度
  - 修复: base.html 加 `#buildCacheProgress` 卡片 (📦 + 标题 + 计时器 + indeterminate progress bar + stage 文字), app.css 加 `.build-cache-progress` 样式 + `bcp-indeterminate` 关键帧
  - console.js: 新增 `renderBuildCacheProgress` 状态机 + `formatBuildCacheElapsed` 计时器; 5 个 `build_cache_*` case 在主圆桌 handle 函数 + audit 路径 (line 1265 附近) 都接进去
  - 行为: 启动卡片 → stage 文字 + elapsed 更新 → complete 后绿色 + 8s 自动淡出; error 红色; heartbeat 只刷新 elapsed 不动 stage
  - 跨路径: audit SSE 流也消费 build_cache 事件, 复用同一张卡片
  - 测试: `tests/test_console_js_progress.py` 用 node + minimal DOM stub 验证 5 个 case + 计时器格式化 (6 个 case 通过)

- **fix(data): eastmoney 路径不再触发 ArrowInvalid regex bug**（2026-08-05 启动复盘）
  - 现象: 日志反复 `Vendor eastmoney has no data for get_news: Invalid regular expression: invalid escape sequence: \u`; 根因 `_patch_akshare_news_escapes` 只在 `get_news_akshare` 内部调用, 而 `get_news_eastmoney` 调 `ak.stock_news_em` 走原版 akshare body, pandas 3.x PyArrow backend 拒收 `r"\\u3000"` raw-string regex pattern
  - 修复: collector.py 模块末尾 `register_all_vendors()` 之后加一次 `_patch_akshare_news_escapes()` 全局 monkey-patch, 让所有用 `ak.stock_news_em` 的 vendor 都走 patched 版本
  - 测试: `tests/test_collector_akshare_patch.py` 6 个 case — 验证 `_AKSHARE_ESCAPES_PATCHED` 在 import 时被 set, `ak.stock_news_em.__name__ == "_patched_stock_news_em"`, patch 幂等, get_news_eastmoney_global 用 `stock_info_global_em` 不受 patch 影响 (契约)
  - 影响: 缓解 eastmoney 路径的冷启动噪音, 实际是 news 路径的兜底更稳, 不影响 build_cache 主流程


- **fix(roundtable): Risk Agent block 静默被吞, 推荐与风控不一致**（2026-08-04 22:55 圆桌复盘）
  - 现象: 圆桌里 Market / Analysis / Risk 三席全部 `stance=block`, 但前端仍展示 2 只 ETF 推荐 — 硬风控被旁路
  - 根因: `_collect_risk_blocked_etfs` 用 `\d{6}` 抓 6 位数 (e.g. `513190`), 但 `pool_codes` 存的是带后缀的 `513190.SH` 形式 — `code in pool_codes` 永远 False, 过滤层不生效
  - 修复: 双索引 `pool_codes` (canonical) + `pool_bare_codes` (无后缀), 同时识别 `513190` 和 `513190.SH` 两种写法, 输出统一为 canonical 形式供下游 filter 消费
  - 回归测试: `tests/test_market_hotspot_autogen.py` 加 4 个 case (裸号 / 带后缀 / 非 block 不命中 / 池外 6 位数不命中)
  - 守约: 硬风控不可覆盖 (§3.1) — 修复落在过滤层, 不改 prompt, 也不让 LLM 重新评估
  - 详见 ADR-0012

- **fix(web): verdict metadata.timings / final_decisions_applied 永远空 / false**（2026-08-04 圆桌复盘）
  - 现象: UI 端"耗时: -" + "最终决策应用: false" 永远显示, 圆桌实际跑了但元数据没回传
  - 修复: 后端 `_run_market_hotspot_roundtable` 用 `time.monotonic()` 计 `data_ms` / `roundtable_ms` / `total_ms` 写入 `metadata.timings`; `final_decisions_applied` 现在按 `(etf_count > 0) ∧ (¬all_candidates_risk_blocked)` 计算, fallback 路径固定 False
  - UI: `compactPairs` 直接渲染 timings, `最终决策应用` 字段也跟着真值变化

- **fix(web): verdict 后 "等待下一席位" 不清空**（22:35 旧流半截卡住, 22:55 新流叠加显示）
  - 现象: 旧流在 verdict 之前中断, `activeSpeaker` 永远停在"等待下一席位", 下一轮圆桌开始时也没强制清场
  - 修复: verdict 事件触发时, 强制 `activeSpeaker.textContent='圆桌已结束'` 并把所有 `is-typing/is-active` 的 seat 标 done; `setLiveStatus` / `sessionSummary` / `updateRunStep` 也按 risk_veto 走 warn 分支

- **fix(web): Risk 显式 block 时 UI 没明显提示**
  - 现象: `etf_recommendation.items=[]` + 静默 verdict 文字, 用户不知道"为什么没推荐"
  - 修复: 事件层加 `risk_veto: True` 标志; verdict 顶部插一条 `⛔ Risk Agent 否决了所有候选 ETF` 红色 banner; `sessionSummary` / `setLiveStatus` / run step 都走 warn 分支
  - CSS: 新增 `.verdict-banner.risk-veto` 样式 (复用 `--red-soft` 变量)

### Added
- **fix(web): gate ready 状态区分「今日 vs 交易日」+ 数据量单位「天」**（用户反馈 P0: 时间不符 / 数据量不符）
  - 后端 `data/health` 在周末/节假日会 fallback 到最近交易日，但前端之前只显示 fallback 后的交易日，用户看不出"为啥是 7-31 不是 8-2"
  - v3.x 第一版：hero 标题 + 副标会显示 `数据已就绪 · 2026-07-31 (2026-08-02 无行情)` + `今日 2026-08-02 非交易日, 已 fallback 到 2026-07-31`
  - v3.x 第二版（按用户反馈精简）：去掉 `(今日 X 无行情)` 尾巴和"fallback"描述，统一用「无今日本地缓存」一句话说清；保留 trade_date 方便用户看用的是哪天的数据
  - 单位从「行」改「天」：`1 行` → `1 天`；`dailyRows > 1` 时 statLabel 改成「缓存命中」否则「1 天数据」

- **fix(web): send 拦截 message 改友好（user 反馈"点立即采集报错数据未就绪"）**
  - send 按钮触发 gate 拦截时，原 message "数据未就绪, 请先在「数据准备」区域采集并缓存..." 含糊且 tech
  - 改成 "今日无本地缓存, 请先在「数据准备」区域点「立即采集」拉取..." — 跟 gate hero 描述对齐
  - system turn 标题从「数据未就绪」改「数据准备未完成」（更软）
  - send 按钮 hover title 也对齐

- **feat(memory): 清空记忆功能**（用户反馈 P0: 没有手动清理入口 + 复盘和抽屉数据不一致）
  - `MemoryStore.list_conversations()` v3.x: 聚合 `conversation` / `decision` / `decision_event` 三种 kind（之前只挑 conversation，导致抽屉 + 复盘 tab 永远显示"暂无历史"）
  - 决策/事件类没 `conversation_id` 字段，兜底为 `decision::<date>::<ticker>`
  - 新增 `MemoryStore.clear_all(kinds=None)` 方法：删全部或按 kind 删（`["decision", "decision_event"]` 保留 conversation）
  - 新增 `DELETE /api/v1/memory/clear?kinds=...` 端点
  - 复盘 tab 右上角加「清空记忆」按钮（红色 trash icon + 红色 ghost 风格）
  - 抽屉「对话记忆」加同名按钮
  - 二次确认 dialog：标题 + 描述 + 关键名加粗红 + 取消/确认（amber retry 风格）
  - 确认后自动刷新抽屉 list + 复盘 tab body
  - 新增 `tests/test_memory_agent_aggregations.py`（5 测试：decision/decision_event 聚合、mixed 模式、clear_all 三种）

- **feat(simulator): 对照模拟器 (counterfactual) 替换旧纸面账户**（option B: 「当时跟着钱盾会怎样」回放）
  - 新增 `src/advanced_trading_agent/simulator/counterfactual.py`：读 `memory_agent.py` JSONL 历史决策 + 拉 `get_daily` 真实历史价，模拟"实际持仓 (不动)" vs "跟着钱盾 signal (RECOMMEND→买 / REJECT→清仓 / WATCH+NEUTRAL→不动)" 两条 P&L 曲线
  - 钱盾 signal 规则：`RECOMMEND` + 当前持仓为 0 + 现金充足 → 买入 `unit_shares` (默认 100)；`REJECT` → 按 close 全部卖出；`WATCH/NEUTRAL` → 不动
  - 输入：用户实际持仓快照 (ticker / shares / cost_basis) + 起始日 + 结束日
  - 输出：日期序列 + 两条 P&L 曲线 + summary (actual_final / qiandun_final / outperformance / outperformance_pct) + 钱盾调整动作明细
  - 端点：`POST /api/v1/simulator/counterfactual` (body: `{holdings, start_date, end_date, unit_shares?}`)
  - Web tab: 旧的"账户 / 纸面账户概览" tab 整体替换为"复盘 / 对照" — 左侧表单 (实际持仓 JSON + 起始/结束日 + 每次买入) + 右侧结果 (SVG 折线图 + 调整动作列表 + summary 数字)
  - SVG 折线图自绘 (不引入 CDN 依赖)：两线条 (蓝=实际 / brand=钱盾) + 透明面积底色 + 网格 + 买/卖动作 marker
  - CSS 用现有 `--blue` / `--brand` / `--green` / `--red` 变量，亮/暗主题自适应
  - 新增 `tests/test_simulator_counterfactual.py` (18 个测试：日期生成 / 各种 signal 规则 / 多持仓聚合 / 边界条件 / 真实数据回放)

- **feat(web): 数据准备 gate v3 — hero + vendor 表 + 重试数据源按钮**（P0: 数据源总是一次性拉不完 → 加可视化降级信号 + UI 手动重试兜底）
  - 4 状态：`checking` / `not_ready` / `degraded` (NEW) / `fetching` / `ready`；`degraded` 表示部分数据缺失但仍可开会（用户主动选择重试或忽略）
  - hero block：左侧 36px 圆形图标（与状态色联动）+ 主标题 + 副标（mono font 详细状态）+ 右上统计 (`X行` / `缓存命中` / `5/15 失败` 等)
  - vendor 状态表：4 列等宽（local_cache / akshare / eastmoney / mootdx），每列圆点 + 名称 + 右侧 meta（命中数 / 失败数 / 重试次数），从 health 端 `probes[].route_trace` 汇总推断
  - 失败票 pills：degraded 状态显示，最多 12 个，超出 +N
  - 「重试数据源」按钮 (amber 配色 + 数量 badge) 在 degraded / not_ready 状态显示，调用同一 `startDataGateFetch()` 重新发起 SSE
  - ready 状态收成单行：日期 / 板块 / 资金 / 新闻 汇总 + 「重新采集」ghost 按钮
  - `vendor_router.route_to_vendor` 加 `_is_transient_error()` 检测 + 同 vendor retry with backoff (`ATA_VENDOR_RETRY_MAX=3`, `ATA_VENDOR_RETRY_BACKOFF="0.5,1.0,2.0"`)；覆盖 `ConnectionError` / `TimeoutError` / `RemoteDisconnected` / `BadStatusLine` / `requests.exceptions.ChunkedEncodingError` / `urllib3.*` 错误类
  - `vendor_router._record_route_attempt` 加 `attempts` 字段，便于 UI / 日志 / 排查

### Fixed
- vendor_router None / 空 list 返回被误分类为 fail → 修复为 no_data 并返回 NO_DATA 哨兵
- vendor_router `test_all_vendors_fail_fatal` 在限流场景下被错误归类为 NO_DATA → 修复优先级 `last_no_data` 与 `first_error` 冲突时的最终返回

### Changed
- `setDataGateState(state, label, summary, opts)` 新增第 4 参数 `opts.hero = {title, stat, statLabel}`；degraded 状态时 `dataReady` body attr 仍为 `true`（允许 round 启动；用户可手动重试缺失部分）
- `gateBlocksSend()` 增加 degraded 不阻断
- IIFE 顶部声明 `dataGateState` / `dataGateFetchCtrl` / `dataGateFetchTimer` / `dataGateFetchStartedAt` / `dataGateFailedTickers` / `dataGateVendorStatus` / `dataGateLastFailedVendor`，修复 TDZ 报错

### Tests
- `test_vendor_router.py` 18 全过（含新修的 `test_none_return_treated_as_no_data` + 老的 `test_all_vendors_fail_fatal` / `test_fallback_on_rate_limit` / `test_fallback_on_not_configured`）
- `test_simulator_counterfactual.py` 18 全过（日期生成 + signal 规则 + 多持仓 + 边界 + 真实回放）
- `test_memory_agent_aggregations.py` 5 全过（decision 聚合 + mixed 模式 + clear_all 三种）
- 单测 785 通过（vendor 18 + simulator 18 + memory 5 + 之前 744），ruff check 0 errors
- 手动烟测: 启动 web → 圆桌 tab → 看到 v3 gate "数据已就绪"（今日 2026-08-02 非交易日 → fallback 到 2026-07-31, local_cache 6 命中, akshare/eastmoney/mootdx 未触发）
- 手动烟测: 启动 web → 复盘 tab → 看到右上角"清空记忆"按钮 + 抽屉里同名按钮 → 点击 → 二次确认 dialog → 取消/确认（amber retry 风格）
- 手动烟测: 启动 web → 账户 tab → 看到"复盘 / 对照"表单 → 填示例 → 跑对照 → 看到 SVG 曲线 + summary

### Notes
- server-side retry 是核心修复, UI 重试是兜底: 80% 的 akshare Connection aborted 由 `route_to_vendor` 同 vendor 重试 3 次自动恢复, 不再 fall through 到 mootdx
- vendor 表当前只展示 health 端点返回的 route_trace 里的 vendor（local_cache / akshare / eastmoney / mootdx 等）；SSE 采集过程中的 `ticker_end` 事件携带 `vendor`/`status` 时也会实时更新
- ready 状态下 `data-gate-field` (交易日/TopN) 隐藏, 让 ghost 按钮占主位; 避免视觉冗余

### Removed (开源重构)
- **chore(open-source): 删除 ATA_WEB_AUTH_TOKEN 鉴权系统**（15+ 文件, 19 个测试）
  - 删除 `web/security.py` 里 `is_auth_required` / `extract_bearer_token` / `verify_auth_token` 等鉴权函数（保留 `RateLimiter` / `client_ip_from_headers`）
  - `web/console.py` 删除 `_request_auth_token` / `_auth_failure` / `_print_tenant_banner` 等单租户相关代码
  - 删除 `tests/test_console_auth.py`（19 个测试）
  - 清理 `.env.example` / `docker-compose.yml` / `.github/workflows/smoke.yml` / `scripts/smoke.{ps1,sh}` / `scripts/preflight_check.py` / `run-web*.ps1` / `tests/test_api_v1.py` / `tests/test_health_metrics.py` / `tests/test_web_ui.py` / `tests/test_console_web.py` / `tests/test_p0_features.py` / `tests/test_preflight_check.py` / `tests/conftest.py` / `README.md` / `docs/LAUNCH.md` / `docs/API.md` / `AGENTS.md` / `harness/AGENT_CONTEXT.md` / `docs/research/launch-readiness-2026-07-31.md` 里的 ATA_WEB_AUTH_TOKEN 引用
  - 鉴权语义：开源项目 → 通过反向代理做访问控制（nginx/caddy 等），web console 自身不再做 token 鉴权
  - 所有保留的代码里 ATA_WEB_AUTH_TOKEN 字样仅为注释（解释删除原因），实际代码不再引用

- **feat(web): 数据准备 gate (v6: 先取数, 再开会)**（用户反馈 P0，圆桌前置条件硬隔离）

### Fixed
- 圆桌 UI: 4+ 席位 + `table-core` + user 卡片挤在 320px 高的 `roundtable-map` 里、彼此覆盖；通过 seat 文字截断 + 隔离 stacking context 修复

### Changed
- `bindTradeDateInput` 在 `change` 事件时也同步 `dataGateDate` 并 `checkDataGate()`，让 gate 与"路线判定"的交易日是同一事实源
- 数据 tab 扫描结束事件 hook: 自动刷新 gate（跨 tab 状态同步）

### Tests
- 单测 781 通过, ruff check 0 errors
- 手动烟测: 启动 web → 圆桌 tab → 看到 gate 卡片"数据已就绪"（local_cache 命中）→ 改交易日 → gate 重新检查

### Notes
- 8s 超时是 health 端可能阻塞的兜底，正常 cache_only 路径 < 200ms
- 没改 `hard_risk.py` / `data_agent/` 任何文件（只读 health + scan stream）
- 没动 LangGraph state schema (满足 §3.5)

- **feat(decision): SystemDecision 加 NEUTRAL 枚举（数据不足语义）**（P0 prefactor，issue 0001，ADR-0011 + ADR-0008 v2 V3 规则 18-20 + ADR-0009 v2 决策 6）
  - `DecisionType` 加 `NEUTRAL` 枚举值（rank=2，RECOMMEND=3, WATCH=1, REJECT=0；NEUTRAL 在 WATCH 之上给用户更强的"不要交易"提示）
  - `SystemDecision` 字段加 `neutral_sources: list[str]` + `data_dimensions_degraded: list[str]`（`default_factory=list` 隔离，跨实例不共享）
  - `system_agent._DECISION_RANK` 加 `NEUTRAL: 2`，`RECOMMEND` rank 2 → 3
  - `config.py` 加 `roundtable_config.roundtable_neutral_priority=True` + `neutral_skip_attribution=True` + `strategy_rules.rubric_thresholds.neutral_floor=0`
  - `specs.py` system Agent spec `output_contract` 加 NEUTRAL 行为约束（reasoning 必写 data_status 来源 + position=None + alpha_source=[]）
  - `specs.py` memory Agent spec `output_contract` 加 NEUTRAL 跳过 signal_attribution
  - 新增 `tests/test_neutral_decision_path.py`（11 个测试，3 类：rank/fields、position=None、config flags）
  - 新增 `tests/fixtures/roundtable_neutral_prefactor.json`（最小 NEUTRAL 决策数据形状）
  - ADR-0008 v2 / ADR-0009 v2 / ADR-0011 状态"草案"→"接受" + 实施状态"P0 已落地 2026-08-01"
  - **retro-compat**：所有现有测试（701 个）通过，NEUTRAL 是新枚举值不破坏历史 JSONL 读取
  - **P0 边界**：仅 schema / spec / config 准备，未实现 `vote_aggregator.aggregate_with_neutral_check` 与 `memory_agent` skip_attribution 早返（这两块属于 issue 0005 S4）
- **feat(roundtable): industry_quality Agent 端到端 NEUTRAL 路径**（issue 0002）
  - 新增申万 ↔ 中证静态映射、industry_quality spec/workflow node/fixture/tests；mapping 缺失输出 `data_status=insufficient` + NEUTRAL。
- **feat(roundtable): etf_microstructure Agent 端到端 NEUTRAL 路径**（issue 0003）
  - 新增 ETF 执行性阈值、`check_etf_execution`、workflow node、console 灰显、fixture/tests；流动性与规模不足触发 NEUTRAL。
- **feat(roundtable): 4 席 H/P/U/R 加权投票与 6 pattern 矛盾检测**（issue 0004）
  - `aggregate_with_neutral_check` 完整实现 0.55 权重、±0.20 normalized 阈值、60% consensus；`contradiction_detector` 改为 H/P/U/R 6 pattern。
- **feat(roundtable): pre_roundtable_evidence 节点 + NEUTRAL 优先路径**（issue 0005）
  - 新增 deterministic tool_node，workflow 在 Round 1 后汇总 data_status；System Agent 读取 insufficient report 后强制 `DecisionType.NEUTRAL`。
- **feat(roundtable): Round 2 e2e smoke + memory NEUTRAL 归因隔离**（issue 0006）
  - `scripts/smoke.{ps1,sh}` 增加四场景 deterministic smoke；`memory_agent.store_decision` 对 NEUTRAL 仅写 event，不进入 pending decision/auto-review。

### Changed
- **docs: AGENTS.md §4 / §8 改写为 Windows + macOS / Linux 双平台命令表**（v1.0 → v1.1）
  - §4 必做测试：`bash` 代码块替换为 PowerShell / bash 双列命令表；e2e 烟测改用 `scripts\smoke.ps1`（PowerShell）与 `scripts\smoke.sh`（bash）
  - §8 常用命令：所有命令拆为 Windows (PowerShell) / macOS · Linux (bash) 两列；启动 web 时明确先激活 venv
  - 新增 §8.1 Windows 特别注意：venv 优先级、ExecutionPolicy、`pwsh` vs `powershell`、Tee-Object 日志写法
  - §11 版本号 v1.0 → v1.1
- **lint: ruff check 通过**（45 → 0 errors）
  - 38 个 F401 / F841 / E / W 类由 `ruff check . --fix` 自动修复
  - 6 个 F841 手动清理：`tests/test_workflow.py:112,120` 删除未用 `wf = create_workflow()`；`tests/test_market_hotspot_e2e.py:48,56` 删除未用 `last_event_at`；`tests/test_market_hotspot_autogen.py:75,82` 删除未用 `captured` / `started_at`；`tests/test_system_agent_helpers.py:367` 删除未用 `rubric = _format_round2_context({})`
- **docs: harness/AGENT_CONTEXT.md §5 同步改写为双平台命令表**
  - 与 AGENTS.md v1.1 对齐：启动 / 测试 / lint / curl / 烟测全部 PowerShell + bash 双列
  - PowerShell 用 `irm`（`Invoke-RestMethod`）替代 `curl`
  - §6 新增「2026-07-31 · lint + 烟测收尾」条目；§9 P2 ruff 错标记 ✅ 完成；最后更新时间注明
- **docs: README.md 全面对齐双平台命令**
  - 顶部 AUTH_TOKEN 安全提示：PowerShell 块生成 32 字节 token（兼容 PS 5.1，不依赖 `[Convert]::ToHexString`），bash 块保留 `openssl rand -hex 32`
  - 「快速开始」加 venv 创建/激活步骤：Windows `python -m venv .venv` + `$env:Path = ".\.venv\Scripts;$env:Path"`；macOS / Linux `python3 -m venv .venv` + `source .venv/bin/activate`
  - 「安装」改为 6 行双平台表格：克隆 / 进入 / 建 venv / 激活 / 装核心 / 装扩展
  - 「配置」改为双平台表格：`Copy-Item` vs `cp`
  - 「运行」拆为 PowerShell / bash 两个独立代码块，并加 venv 未激活会 ImportError 的提醒
- **fix: .env 修复 provider / model 与 key 不一致**
  - 根因：`ATA_LLM_PROVIDER=qwen` 但只设了 `DEEPSEEK_API_KEY`，`ATA_LLM_MODEL` 未设走默认 `qwen-flash`
  - 修复：`ATA_LLM_PROVIDER=deepseek`、`ATA_LLM_MODEL=deepseek-chat`、`ATA_DEEP_THINK_LLM=deepseek-chat`、`ATA_QUICK_THINK_LLM=deepseek-chat`；`# DASHSCOPE_API_KEY=` 留切回 qwen 的提示
  - 影响：web console 调 LLM 终于通了（之前是「no apikey」→ SSE error → 「运行异常 / 错误：查看下方裁定区」）
- **feat: market_hotspot 圆桌 4 → 5 圆桌（加 Event_Agent 显式吃新闻/事件）**
  - 之前 4 个 specialist: Market_Agent / Analysis_Agent / Auditor_Agent / Risk_Agent
  - 加 Event_Agent: 专门看 `local_cache/sector_news/<date>/*.json` + `local_cache/news/<date>/*.json`，从「新闻驱动」角度评估板块轮动
  - 新增 `_load_news_context(trade_date)` helper，5 板块 + 5 个股新闻注入 system_message
  - `_SPEAKER_REMAP` / `MARKET_HOTSPOT_TEAM_SIZE` 同步: 4 → 5
  - `RoundtableAgentOutput.agent: Literal["Market", "Event", "Analysis", "Risk"]` schema 之前已预留 Event，**只缺接线**——本次补上
  - 测试更新: `_fake_stream` 加 Event_Agent 事件；断言 5 agents 都发话
- **fix: `_build_agents` `change_pct` 字段 None 触发 `NoneType.__format__`**
  - 之前 `g.get('change_pct', 0):+.1f%` 在 value 是 None 时不会触发 default 0，崩溃
  - 修复: `(g.get('change_pct') or 0):+.1f%` 显式 None → 0 fallback
  - 影响: 之前 round 在 2026-07-15 数据下巧合不崩，今天 2026-07-31 有 ticker `change_pct=None` 暴露了 bug
- **feat: ETF 候选池注入真数字 (Risk Agent 硬风控落地)**
  - 新增 `_load_etf_spot_map(trade_date)` 读 `local_cache/etf/etf_spot_<date>.json` 建 `code → spot` 索引
  - `_build_etf_pool_context` 加 2 列: 成交额(万) / 折溢价(%)，数字来自 etf_spot 真数据
  - Risk_Agent 之前输出「流动性 ≥ 500 万元/日 **未核实**」——现在拿到数字直接做表判断
  - 没数据的 fallback: 显示 "成交 -" / "折溢 -" (不静默, 不崩)
  - `tests/test_etf_spot_enrichment.py`: 7 个用例覆盖 happy path / 缺数据 / null 字段 / 旧 format
  - 实测: Risk Agent 表格化输出 159852.SZ 成交 13.8亿 / 588790.SH 3.5亿 + 折溢价 +0.00% / +0.01% → 两条候选都 ✅ 通过

### Added
- **scripts/smoke.{ps1,sh} 启动前端口预清**
  - `smoke.ps1`：用 `Get-NetTCPConnection` 找占用 `$Port` 的 PID，`Stop-Process -Force` 杀掉再启动
  - `smoke.sh`：用 `lsof -ti:$PORT`（或 `fuser` 兜底）查 PID，`kill -9` 杀掉再启动
  - 解决 "smoke 跑过一次后端口残留、第二次启动报 `[Errno 10048]`" 的问题
- **scripts/preflight_check.py** — 启动 web / 跑 e2e 之前先校验 LLM 配置
  - 查 LLM provider 是否在白名单、所选 provider 对应的 API key env 是否在 .env / 进程环境里
  - 抓占位符（`your_key_here` / `changeme` / `<...>` 等）、形态校验（key 长度/前缀）
  - 可选 `--check-llm` 真调一次 LLM 验 key 有效；`--strict` 让 WARN 也算失败
  - 跨平台：CWD 优先找 `.env`，找不到用脚本所在项目根；进程 env 覆盖 .env（CI 友好）
  - 退出码：0 通过 / 1 ERROR / 2 --strict 下 WARN
  - `tests/test_preflight_check.py` 9 个用例：happy path / provider-key 错配 / 占位符 / 未知 provider / strict / env 优先 / 数据目录不可写 / placeholder helper
- **Web console: LLM 三件套（Provider / Model / API Key）实时自动保存到 localStorage**
  - 升级前：API key 走 `sessionStorage`（关 tab 即清），只在 `blur` / `change` 触发；Provider / Model 完全不持久化
  - 升级后：三件套统一走 `localStorage` 跨 tab 持久；`input` 事件 + 250ms debounce 实时保存；右上角「已保存」徽章 1.2s 闪烁反馈
  - 新增「✕」清空按钮（API key 专用）：清输入 + 删 localStorage + 复位显示
  - `console.js` 新增 `_autoSaveLlm(inputEl, storageKey, onChange)` 通用 helper + `_debounce` / `_flashSaved` 工具
  - `base.html` LLM 设置抽屉三个 label 都加 `<em class="saved-flash">已保存</em>`；API Key 行加 `#apiKeyClear` 按钮；hint 文案说明 localStorage + X-LLM-* header 临时覆盖
  - `app.css` 新增 `.saved-flash` 样式：暖陶色徽章、淡入淡出、`pointer-events: none` 不挡输入
- **Tushare Pro 数据源**（[ADR-0005](./docs/ADR/0005-tushare-vendor.md)）
  - 新增 `tushare>=1.4.0` 依赖（`pyproject.toml` 新增 `tushare` extra，加入 `data` extra）
  - 新增 `TUSHARE_TOKEN` 配置项（`.env.example`）
  - `data_agent/vendor_router.py` 的 `DataVendor` 枚举加 `TUSHARE`
  - `data_agent/vendor_throttle.py` 加 tushare 节流（0.4s 最小间隔 / jitter 0.1-0.3）
  - `data_agent/collector.py` 新增 4 个 vendor 实现：
    - `get_daily_tushare` — A 股日线（默认前复权，复用 Tushare 复权因子）
    - `get_etf_universe_tushare` — ETF 基础信息（`fund_basic(market="E")`）
    - `get_etf_daily_tushare` — ETF 日线（不应用复权）
    - `get_financial_tushare` — 财务指标快照（`fina_indicator(limit=8)`）
  - `config.py` 的 `data_vendors` 链：market_data / fundamental_data / etf_data 加 tushare 作为兜底
  - `tests/test_tushare_collectors.py` — 9 个单测覆盖归一化、复权、单位换算、vendor 注册、env 文档
- **后端: 风控仪表盘 / KPI 证据网格**（v5 UI 配套）
  - `GET /api/v1/risk/snapshot` — 综合分（0-100）+ 5 项指标（单票仓位 / 行业集中度 / 估值分位 / 止损线 / 单日最大回撤）+ 阈值
  - SSE `evidence_kpi` 事件 — 8 KPI 网格（领涨板块 / 涨停家数 / 主力净流入 / 板块新闻 / 北向资金 / 龙虎榜 / 涨跌停比 / 数据覆盖），在 `data_source` 事件之后 emit
  - `console.py` 新增 `_KPI_DEFS` 与 `_evidence_kpi_from_data_items()` helper
- **4 Tab UI 升级（v5 暖色风格）**
  - 账户 Tab：4 个 stat grid（总资产 / 现金 / 累计盈亏 / 持仓委托）+ 现金占比进度条 + 持仓表 + 委托表 + PnL 卡片
  - 风控 Tab：4 项硬风控阈值 stat grid（单票 / 行业 / 总仓位 / 现金占比）+ 流动性 + 冲击成本 + 数据源健康表 + 硬风控不可覆盖说明
  - 数据 Tab：保持实时扫描（SSE）+ 数据源健康表
  - 复盘 Tab：决策卡片（红/绿/黄左边框按 推荐/拒绝/观察 区分）+ 近期会话表
  - 新增 ~400 行 v5 CSS（`.v5-stat-grid` / `.v5-table` / `.v5-decision` / `.v5-side` / `.v5-status` / `.v5-meter`）
  - 8 个 console.js v5 renderer 替换默认 JSON dump
  - `console.js` `hydrateBody` / `hydrateTab` 通过 `window.__v5.tabRenderers` 路由表按 endpoint 选 renderer
- **后端: `/api/v1/data/health` 修复** — 之前用 `JSONResponse(content=..., default=str)`，Starlette 的 `JSONResponse.__init__` 不接受 `default` 关键字参数 → 500。改为 `jsonable_encoder(...)` 包装
- **后端: `loadStatus` envelope 解包** — `console.js` 的 `loadStatus` 之前没解 envelope，导致 `d.llm_provider` 是 undefined。已加 `const d = (env && env.ok && env.data) ? env.data : env;`


### Changed
- **Web UI v5 升级**（暖色升级 + 中密度）
  - 顶栏：状态/会话/成本三组从左侧移到品牌右侧；新增 4 个顶栏 icon-btn（审计/记忆/日志/设置）+ 主题切换 + 新对话
  - 圆桌 Tab 改两栏布局：左侧主流程（证据看板 / 圆桌视图 / 对话流 / 裁定 / ETF 推荐），右侧侧栏（风控仪表盘 / 数据源状态）
  - 证据看板新增 8 KPI 网格（领涨板块 / 涨停家数 / 主力净流入 / 板块新闻 / 北向资金 / 龙虎榜 / 涨跌停比 / 数据覆盖），由后端 `evidence_kpi` SSE 事件驱动
  - 风控仪表盘：综合分（0-100）+ 5 项指标（单票仓位 / 行业集中度 / 估值分位 / 止损线 / 单日最大回撤），由后端 `GET /api/v1/risk/snapshot` 驱动
  - 数据源列表：每条供应商一行，含延迟与状态色点；每 5 分钟自动刷新
  - 圆桌对话气泡：角色色条（moderator=brand / risk=red / evidence=blue）+ 衬线标题 + 证据 ID pill 引用
  - 底部输入区：Live Mode 切换 + 4 个快捷任务 chip + 主按钮（预检 / 发送）+ 完整快捷键提示（Enter / Shift+Enter / `/` / Esc / r / n）
  - 移动端断点升级到 768/480 px；KPI 网格 4→2→1 列
  - 衬线字体 `DM Serif Display` 用于标题（路线判定、裁定、ETF 推荐、对话席位），无衬线 `Outfit` 用于正文，等宽 `JetBrains Mono` 用于数据
  - 暗色模式完整适配，所有面板/侧栏/KPI 网格都有 `--bg-X` 变量切换

### Added
- **后端 API**: `GET /api/v1/risk/snapshot` — 综合风险分 + 5 项风控指标，前端 v5 侧栏风控仪表盘使用
- **SSE 事件**: `evidence_kpi` — 在 `data_source` 事件后 emit，携带 8 KPI 网格数据（领涨板块/涨停家数/主力净流入/板块新闻/北向资金/龙虎榜/涨跌停比/数据覆盖）；后端 helper 在 `web/console.py::_evidence_kpi_from_data_items`
- **Mockup 设计稿**: `docs/mockups/roundtable-v5.html` — 可在浏览器中打开，用于设计评审与未来回归

### Deprecated
- （待添加）

### Removed
- （待添加）

### Fixed
- 修复 Web console 启动回归：清理风险快照未使用变量，并恢复启动 smoke 覆盖的 `/healthz`、`/readyz`、metrics 和首页路径。
- 修复记忆会话高频写入时裁剪顺序不稳定、纸面账户合成代码卖出回归、scanner 新闻正文 enrichment 测试域名提前失败，以及 onboarding/API Key 模板标记漂移。
- 修复 Web console 正式圆桌完成后历史对话未写入记忆抽屉的问题。
- 修复夜间模式按钮只切换状态但页面没有暗色主题样式的问题。
- 修复 Windows `scripts/smoke.ps1`：避免覆盖 PowerShell 只读 `$Host` 变量，规范化 `Path`/`PATH` 双键环境，使用仓库内 `data/smoke` 运行目录，并正确校验 `/healthz` HTTP 状态。
- 修复 pytest 无法收集 `tests/test_hourly_debug_daemon.py` 的问题：显式将仓库根目录加入 pytest `pythonpath`，使顶层 `scripts` 辅助包可导入。

### Security
- （待添加）

## [0.2.0] - 2026-07-31

### Added
- **Harness 脚手架**：`harness/` 目录为 AI Agent 与人类开发者共用脚手架
  - `harness/README.md` — 脚手架说明（与 [AGENTS.md § 3 规约](./AGENTS.md) 对齐）
  - `harness/contracts/agent_spec.template.py` — `AgentSkillSpec` v2 6 段模板（参考 `src/advanced_trading_agent/agents/specs.py`）
  - `harness/contracts/prompt_checklist.md` — 16 项 prompt 检查表
  - `harness/contracts/api_design_checklist.md` — 15 项 API 设计检查表
  - `harness/workflows/new_agent.md` — 7 步加新 Agent 流程
  - `harness/workflows/new_endpoint.md` — 5 步加新 API 端点流程
  - `harness/workflows/new_prompt.md` — 3 步改 / 加新 prompt 流程
- **工程化文件**
  - `.pre-commit-config.yaml` — ruff (check + format) + check-yaml + check-toml + detect-private-key + end-of-file-fixer + trailing-whitespace + mixed-line-ending
  - `.github/PULL_REQUEST_TEMPLATE.md` — PR 4 段模板（为什么 / 改了什么 / 怎么测 / 风险）
  - `.github/ISSUE_TEMPLATE/bug.md` — Bug 报告模板（重现 / 期望 / 实际 / 环境）
  - `.github/ISSUE_TEMPLATE/feature.md` — Feature 提案模板（动机 / 方案 / 替代方案）
  - `docs/ADR/0000-template.md` — ADR 模板（状态 / 上下文 / 决策 / 影响）

### Notes
- 本版本不涉及 `src/` 业务代码改动，回归测试面为 0
- `version` 字段语义化：起步 1.0.0，破坏性变更 +1.0，向后兼容 +0.1
- ADR 编号从 0001 起，模板占 0000，禁止复用
- Issue / PR 模板与 `harness/workflows/*.md` 流程一一对应

[Unreleased]: https://example.com/advanced_trading_agent/compare/v0.2.0...HEAD
[0.2.0]: https://example.com/advanced_trading_agent/releases/tag/v0.2.0
