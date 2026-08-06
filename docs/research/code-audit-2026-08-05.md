# 代码审查报告 — 2026-08-05

> **目的**：定位项目代码中的缺陷/可改进点，**仅报告，不修改**。
> 报告分发：agent 团队（verifier）→ coder。
> **硬约束**：不动 `api key` 相关的代码（`config.py` 的 key 读取、`llm/client.py` 的 key 解析、`.env` / `.env.example` 中的 `*_API_KEY` / `*_TOKEN` 行均不在本次改动范围）。
>
> **审查范围**（`src/advanced_trading_agent/`）：
> - `roundtable/` — 圆桌决策（base / market_hotspot / etf_watchlist / vote_aggregator / contradiction_detector）
> - `agents/` — 12 Agent + spec（system_agent / specs）
> - `data_agent/` — 数据获取链路（scanner / collector / local_cache / vendor_throttle / data_health / news / factors）
> - `tool_nodes/` — 圆桌前证据 + 工具白名单
> - `risk/` — 软硬风控（不主动改逻辑，只看与决策的耦合）
>
> **重点关注**：
> 1. **Agent 之间讨论和决策** 是否有可改进的地方
> 2. **数据获取超时** 是否过短（用户反馈"可能会拿不到数据"）
> 3. **不动 api key**

---

## TL;DR — 高优先级（建议改）

| # | 类别 | 位置 | 严重度 | 一句话描述 |
|---|------|------|--------|------------|
| H1 | 决策 | `roundtable/vote_aggregator.py` | 高 | 4 席 NEUTRAL 优先逻辑**与生产路径并存两套实现**，可能漂移；当前生产未走此函数 |
| H2 | 决策 | `agents/system_agent.py` | 高 | 系统 rubric 用 6 类 Agent（M/E/A/B + 风控）打分；圆桌 H/P/U/R 是 4 类——**两套 Agent 体系并存但语义不同**，新人难理清 |
| H3 | 数据 | `data_agent/collector.py` | 高 | 多处 `timeout=3/8/15` 偏短，**3 秒易超时丢数据**；A 股早盘/午盘请求密集时直接降级 |
| H4 | 数据 | `data_agent/data_health.py` | 高 | `PROBE_TIMEOUT_S = 8.0` 对全链路探测偏短，3 个 vendor 串行探测极可能总超时 |
| H5 | 决策 | `roundtable/base_autogen_roundtable.py` | 中 | 圆桌 timeout 默认 120s / max_turns=8 / max_discussion=3 — 5 角色全 round 2 + 3 条自由讨论**可能不够** |
| H6 | 决策 | `roundtable/market_hotspot_autogen.py` | 中 | Auditor 兼任 Moderator 后，Moderator JSON 解析失败 fallback 是 top-3 ETF 候选——**没有写入审计字段标记"这是 fallback"** |
| H7 | 数据 | `data_agent/scanner.py` | 中 | `_scan_limit_up / _scan_northbound / _scan_dragon_tiger` 在 `_route_fn` 抛异常时**静默 return**，`ctx` 不写入失败原因——审计可观测性差 |
| H8 | 决策 | `agents/system_agent.py` + `roundtable/contradiction_detector.py` | 中 | contradiction_detector 用 6 个 H/P/U/R 模式，**system_agent 的 rubric 用 M/E/A/B 字段**，两条线索在 risk_score 计算时未对齐 |

## 中优先级（值得讨论）

| # | 类别 | 位置 | 一句话 |
|---|------|------|--------|
| M1 | 决策 | `roundtable/market_hotspot_autogen.py` L293-336 | `_build_etf_pool_context` 当 `score` 字段为 None 时 `score_part` 走 fallback，但 `amount / premium` 字段缺失时输出" 成交 -" " 折溢 -"——**对 LLM 提示有歧义**，应统一格式 |
| M2 | 决策 | `roundtable/base_autogen_roundtable.py` L240-243 | `max_discussion_messages = 3` 是硬编码 config，3 条自由讨论在 5 角色下**基本只够一轮反驳**；如想真正收敛需 ≥ 5 |
| M3 | 数据 | `data_agent/vendor_throttle.py` | vendor cooldown 上限 300s + akshare 失败 3 次后 180s——**A 股开盘 9:30-10:00 期间连续 3 次失败即 5 分钟断供**，对早盘观察池是灾难 |
| M4 | 决策 | `roundtable/etf_watchlist_autogen.py` (类同 market_hotspot) | ETF Watchlist 圆桌用了 4 席（A/E/R + Moderator），与 market_hotspot 5 席**不对称**——前端展示时两路决策结构不一致 |
| M5 | 数据 | `data_agent/local_cache.py` | `LocalCache` 类无明确的"缓存过期"判断；调用方需自查 `cache_entry` 的 `as_of`——文档缺 |
| M6 | 决策 | `tool_nodes/pre_roundtable_evidence.py` | `collect_pre_roundtable_evidence` **只看 industry_quality / etf_microstructure 两个 source**——其他 4 个 Round 1 Agent (M/E/A/B) 的 data_status 完全被忽略，**NEUTRAL 触发面被收窄** |
| M7 | 决策 | `agents/system_agent.py` L883-896 | post-LLM override 顺序是 HARD → SOFT → soft_assess → neutral → rubric_floor——**顺序硬编码**，但 rubric_floor 可能在 neutral 之后**再次覆盖** NEUTRAL，不一致 |

## 低优先级（观察）

- L1：`market_hotspot_autogen.py` L154 `change_pct` 若为 None 时 `f" 涨跌 {change:+.2f}%"` 不会执行（已 `isinstance` 守），但 L256-290 `_load_etf_spot_map` 在 raw 字段是字符串数字时直接忽略——可能丢数据
- L2：`vendor_throttle.py` 用 `threading.Lock` 守 `_STATE`，但 `throttle_vendor` 在 `asyncio` 调用时**不会让出**——高并发下阻塞 event loop
- L3：`agents/specs.py` 的 `AgentSkillSpec` 是 frozen dataclass，**v2 字段全默认空**——`create_*_agent` 如果不主动 wire，**实质上 v2 spec 没人用**（注释里说"v3.x 才接"，但 v3 还没启动）

---

## 详细问题

### H1 — `vote_aggregator.py` NEUTRAL 优先逻辑 vs 生产路径漂移

**位置**：`src/advanced_trading_agent/roundtable/vote_aggregator.py:110-156`

**事实**：
- 文件 docstring **自己写**："生产路径无调用方 — 当前 ADR-0011 的 NEUTRAL 强制由 `system_agent._apply_pre_roundtable_neutral_override` 实现，本函数是 4 席加权投票的参考实现/可执行 spec。两套逻辑可能漂移"。
- 也就是说 4 席 NEUTRAL 强制逻辑（vote_aggregator）和生产路径（system_agent）**是两个独立实现**，且加权参数（`DEFAULT_WEIGHTS = hedger:0.20, policy:0.15, unlocks:0.15, risk:0.05`）只活在 `vote_aggregator.py` 里，**production 永远用不到**。

**风险**：
- 改了 `vote_aggregator.py` 的 weights 不会影响生产。
- 改了 `_apply_pre_roundtable_neutral_override` 不会影响 vote_aggregator 测试。
- 单元测试**绿**不代表生产**对**。

**建议**（agent 团队决定）：
- **方案 A**：把 `vote_aggregator.aggregate_with_neutral_check` 接到生产路径，**删** `_apply_pre_roundtable_neutral_override`（需要写 ADR）。
- **方案 B**：明确 `vote_aggregator.py` 是 **死代码**，把测试迁移到生产路径，**删函数**（详见 `AGENTS.md §7`，删测试要先迁移）。
- **方案 C**：保持现状，加一个 CI 检查：每次 `_apply_pre_roundtable_neutral_override` 改了就同步检查 `aggregate_with_neutral_check` 的 spec。

**约束**：不动 api key。

---

### H2 — 两套 Agent 体系并存

**事实**：
- `agents/system_agent._build_system_rubric`（L113-272）使用 6 个评分维度：`market_score / event_score / analysis_score / backtest_score / memory_score / risk_score`——对应 Round 1 的 **M / E / A / B** + 风控 + 记忆。
- `roundtable/vote_aggregator.aggregate_with_neutral_check` 用 4 类：**hedger / policy / unlock / risk**——对应 Round 2 的 **H / P / U / R**。
- `roundtable/contradiction_detector.PATTERNS`（L16-53）也用 H/P/U/R 6 模式：p1_hedger_policy_extreme, p2_policy_unlocks_divergence, p3_unlocks_risk_divergence, p4_hedger_risk_divergence, p5_liquidity_valuation, p6_time_horizon_mismatch。
- 但 `contradiction_detector._check_p5` 又**回退**到 `market_rpt.capital_confirmation` / `event_rpt.direction` 来判 P5——**两套数据源混用**。

**风险**：
- 新人阅读 codebase 不知道 Round 1 和 Round 2 的 Agent 集合不一样。
- 同样的"Hedger"在 contradiction_detector 是 hot_money 的 alias，在 specs.py 是 hot_money 自己的 role——**语义对得上但 mental model 要切换两次**。

**建议**（agent 团队决定）：
- **最低改**：在 `agents/specs.py` 或 `AGENTS.md` 加一张映射表 `Round 1 ↔ Round 2`，明确谁是 Round 1 only、谁是 4 席。
- **推荐改**：把 contradiction_detector 的 P5 改成只读 tier2（删掉对 market_rpt / event_rpt 的回退分支），保持 H/P/U/R 内部一致。
- **约束**：不改 `agents/specs.py` 的 v2 字段结构（破坏性变更需要 ADR）。

---

### H3 — `data_agent/collector.py` timeout 过短

**事实**（grep 全部结果）：
- `collector.py:665 / 1113 / 1190 / 1374 / 2368` 都是 `timeout=3`（5 处）
- `collector.py:2655` `timeout=8`
- `collector.py:2675` `timeout=15`
- `news_text.py:260` `timeout=8`
- `data_health.py:237` `PROBE_TIMEOUT_S = 8.0`

**为什么偏短**：
- akshare / eastmoney 在 9:30-10:00 早盘 + 13:00-13:30 午盘开市瞬间 P99 响应可到 4-6 秒。
- baostock 偶发 socket reset。
- 3 秒 timeout **没有 retry budget**——一次失败直接降级。

**建议**（agent 团队决定）：
- **最小改**：把 5 处 `timeout=3` 提到 `timeout=8`，`timeout=8` 提到 `timeout=15`，`timeout=15` 提到 `timeout=30`。
- **推荐改**：引入 `config.py` 的 `vendor_timeout_default` 集中配置（**不动 api key**），让 vendor 可调。
- **更彻底**：用 `asyncio.timeout` 包裹整个 vendor 链路（已有的 `asyncio.timeout` 在 `data_health.py` 用了），加 exponential backoff retry。
- **约束**：**.env / .env.example 不动 api key**（只动 timeout 配置常量）。

---

### H4 — `data_health.py PROBE_TIMEOUT_S` 偏短

**事实**：
- `data_health.py:237` `PROBE_TIMEOUT_S = 8.0`
- 5 个 probe 串行：a_share_daily / sector_ranking / limit_up_pool / ticker_news / sector_news
- 最坏情况 5 × 8s = 40s 探测时间 — **在 build_cache 链路上**先跑这个

**风险**：
- 5 个 probe 任一 timeout 即整体超时
- 探测结果是"pass/fail"二值，**没有 vendor-level attribution**（虽然有 route_trace）

**建议**：
- `PROBE_TIMEOUT_S = 15.0`（或拆 default probe / fallback probe）
- 加 vendor-level 拆分日志

---

### H5 — 圆桌 timeout / max_turns 可能不够

**事实**：
- `base_autogen_roundtable.py:235-243`：
  - `timeout_seconds` 默认 120s
  - `max_turns` 默认 20（market_hotspot 强制 cap 8）
  - `max_discussion_messages = 3`（两阶段发言后只允许 3 条自由讨论）
- 5 个 Agent + 任务 prompt = 6 条起步；第 1 轮 5 角色轮流 = 5 条；自由讨论 3 条 = **总计 ≤ 14 条 + 任务 1 = 15 条**。
- 但 AutoGen RoundRobinGroupChat 在 moderator 收尾时往往需要 1-2 轮额外讨论来收敛。

**风险**：
- 圆桌"没收敛就退出" → 走 fallback → 前端看到"DeterministicFallback"——**只是 fallback 路径**，决策质量下降。

**建议**：
- `max_discussion_messages` 从 3 提到 5（让 5 角色每人都有一次反驳机会）
- `max_turns`（market_hotspot）从 8 提到 10
- `timeout_seconds` 从 120 提到 180（**注意：与 H3 的 vendor timeout 不同**，这是 LLM 调用总时长）

---

### H6 — fallback 路径未在审计字段标记

**事实**：
- `market_hotspot_autogen.py:381-394` `_coerce_etf_recommendations` fallback 是 top-3 ETF 候选
- 但 `MarketHotspotRoundtableResult` 没有 `is_fallback_recommendation` 字段
- `RoundtableStatus.DETERMINISTIC_FALLBACK` 这个 enum 字段**只在 base_autogen_roundtable 里定义**，**market_hotspot 的 fallback 路径没设置 status**

**建议**：
- 加 `is_fallback_recommendation: bool` 到 `MarketHotspotRoundtableResult`
- 强制 `_coerce_etf_recommendations` 走 fallback 时 `status = DETERMINISTIC_FALLBACK`

---

### H7 — `_scan_*` 静默失败

**事实**：
- `scanner.py:217-223 / 289-293 / 326-334 / 365-371` 在 `_route_fn` 抛异常时**只 logger.warning + return**
- `_scan_northbound` 是少数写入 `ctx["northbound_status"] = {status: unavailable, reason: ...}` 的；其他 channel 都不写
- 审计只看 `ctx["route_trace"]`——**没失败原因**

**建议**：
- 5 个 channel 统一写入 `ctx[f"{channel}_status"] = {status: ok|unavailable, reason: ...}`

---

### H8 — contradiction_detector 与 system_agent 字段未对齐

**事实**：
- contradiction_detector 用 `roundtable_stances` (H/P/U/R)
- system_agent 的 `risk_score` 算的是 `risk_check_1 / risk_check_2 / risk_check_3 / risk_overlay`——**4 个 risk 字段都是 hard_risk.py 的输出**
- LLM 看到的 `risk_check_*` 是 dict，但**没有真的 H/P/U/R 圆桌的 risk 立场**（圆桌的 Risk_Agent 是 AutoGen 的，它在 4 席里也是 "risk" 但语义=hot money 圆桌的 Risk，是 AutoGen 角色不是 hard risk）

**风险**：
- 同名 "risk" 在两个地方含义不同，code review 易混

**建议**：
- 重命名一个：`roundtable.risk_vote`（AutoGen 圆桌的）vs `hard_risk.check_X`（代码层硬风控）

---

### M6 — pre_roundtable_evidence 漏看 4 个 source

**事实**：
- `tool_nodes/pre_roundtable_evidence.py:93`：循环只覆盖 `industry_quality / etf_microstructure`
- Round 1 还有 `market / event / analysis / backtest` 4 个 source **没纳入 NEUTRAL 判定**

**风险**：
- 如果 market/event/analysis/backtest 中某一个 `data_status=insufficient`，**不会触发 NEUTRAL 优先**——但 ADR-0011 §决策 2 说的是"任一 Round 1 evidence Agent 报 `stance=neutral` 且 `data_status=insufficient` → 最终裁定强制 NEUTRAL"

**建议**：
- 循环改成 `("market", "event", "analysis", "backtest", "industry_quality", "etf_microstructure")`
- 写单元测试覆盖 6 source

---

## 推荐分发

**下一步给 verifier（agent 团队）**：
1. 对每条 H1-H8 标"是/否/部分成立" + 证据
2. 给出"必须改 / 建议改 / 暂缓"三档建议
3. 给出"如果改"的最小 patch 范围（避免 scope creep）

**对 coder 的边界**：
- **不动** `api key` 相关代码（`config.py` 的 key 读取、`llm/client.py` 的 key 解析、`.env` / `.env.example` 中的 `*_API_KEY` / `*_TOKEN` 行）
- **不动** `hard_risk.py`（破坏性变更需 ADR，verifier 没拍板前不写）
- **可以**动 vendor timeout、圆桌 max_turns / max_discussion、pre_roundtable_evidence source 集合、fallback 审计字段
- **建议**只动 production 路径或只动 reference impl，**别两个都动**（避免 H1 的两套漂移更严重）

---

**报告结束**。等 verifier 拍板再走 coder。
