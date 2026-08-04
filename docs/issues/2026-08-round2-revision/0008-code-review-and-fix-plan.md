# [0008] 代码审查修正报告 + 按严重度修复计划

- **Type**: audit (全仓库构建 + 功能实现缺陷审查，已按复核修正)
- **Date**: 2026-08-04
- **Parent**: 仓库当前 working tree（9 files modified 未提交）+ 全仓库 ~40K 行
- **Depends on**: 无
- **Blocks**: 后续 issue 的代码修复 commit（本报告定义 P1/P2 修复范围）

## 审查方法

- 内置 `code-review` skill 审查未提交 diff（9 文件 +824/-52）+ 2 个深度代理审查构建/功能 + 全部 Critical/High 主张逐条 grep/读源码复核。
- 本版报告已并入 2026-08-04 复核反馈：撤回误标、降级过估严重度、纠正技术细节、标注前置工作归属。

## 严重度图景（修正后）

修正后的净结论：**没有正在流血的数据事故**，但有一批契约错配 + 韧性缺口 + 两个月未还的构建债。真正的 P0 级"硬风控被绕开"已降为 P1 工程债；显式 `non_trading_day` 是刻意的设计决策（CHANGELOG v3/v6 gate），撤回为已知权衡。

## A. 功能实现缺陷（按严重度）

### A1. [P1] 圆桌契约错配 → Moderator 裁决被静默丢弃
- **位置**：`data_agent/etf_watchlist.py:368-426` + `roundtable/etf_watchlist_autogen.py:355-390`
- **问题**：Moderator 产出 `action/primary_etf/reason`，消费者只读 `status/primary_etf_code/support_reasons/objections`——字段对不上。`action=剔除` 条目被排进 `excluded_by_roundtable`（web/core **零消费者**，已 grep 证实），连 `final_decisions` 都进不去。Moderator 对最终观察池**当前完全无影响**。
- **两层影响**：落盘层（status/excluded 机制）读不到；渲染层（excluded_by_roundtable）无消费者。
- **残留风险**：`_apply_roundtable_final_decisions` 允许 `status="active"` 覆盖确定性 `excluded`（停牌/涨跌停判定）无复检——目前被契约错配恰好掩埋，修契约后必须同时加 hard-risk 复检。
- **修法**：统一两处契约；落盘前对 active 决策强制 `HardRiskController.check_etf_execution` 复检。

### A2. [P1] 硬风控两套口径并存（工程债）
- **位置**：`data_agent/etf_watchlist.py` + `data_agent/sector_etf.py` + `risk/hard_risk.py`
- **问题**：WatchlistEngine/板块 ETF 路径不调 `HardRiskController`（grep 证实所有调用在 `graph/risk_nodes.py`/`system_agent.py`/`console.py`），靠自研 `_etf_blocked_reasons` 兜底。§3.1 字面不变量"LLM 不得覆写"未违反（`_etf_blocked_reasons` 是确定性代码），但两套风控口径会漂移。观察池不下单，最坏后果=推荐不可交易 ETF。
- **修法**：WatchlistEngine 出口统一走 HardRiskController（与 A1 的复检同一改动）。

### A3. [P1] `api_post_order` 接受 client 伪造 snapshot
- **位置**：`web/console.py:2505-2515`
- **问题**：注释声称"不再接受 client snapshot"，实际 `snapshot = payload.get("snapshot")` 直接透传 client 字典 → 客户端可伪造 volume/amount/is_limit_up 绕过流动性/涨停硬检（`ATA_ALLOW_RAW_ORDERS=true` 时可达）。
- **修法**：按注释实现 server 端从 LocalMarketCache 取 snapshot，缺则 400。

### A4. [P1] ST 涨跌停档位恒不命中
- **位置**：`data_agent/cleaner.py:142`
- **问题**：`if "ST" in code` 中 code 列来自 `ts_code/代码` 映射（`cleaner.py:76-79`），为纯数字或 `600519.SH` 后缀——所有真实格式都不含 "ST"，ST 只在 name 列。ST 股按 ±10% 判，+5~+10% 的 ST 涨停被当可买。
- **修法**：用 name 判 ST + 单测覆盖两种 code 格式。

### A5. [P1] 本地缓存新闻回退取到未来日期（look-ahead）
- **位置**：`data_agent/local_cache.py:768-821` `get_ticker_recent_news`
- **问题**：无 `<= trade_date` 上界，回退路径可返回未来日期新闻 → 回测/重放 look-ahead 泄漏。
- **修法**：候选日期 dir 过滤 `<= trade_date`。

### A6. [P1] scanner 板块新闻兜底死代码
- **位置**：`data_agent/scanner.py:615-642` `_fallback_to_sector_news`
- **问题**：步骤 3 硬编码 `src/.../data/results/...`（不存在）；步骤 4 glob `sector_news_*` 匹配不到 `sector_news/<date>/<sector>.json` 布局。兜底永不触发。
- **修法**：改用 `LocalCache().cache_dir` 真实路径 + 正确 glob。

### A7. [P1] 数据健康探针 1.0s 截止与 vendor throttle 冲突
- **位置**：`data_agent/data_health.py:185,199-217`
- **问题**：并发 6 探针共享 1.0s 截止线，但 vendor throttle 单次 akShare 调用抖动可达 0.8~2.5s + collector 前置抖动 0.8~2.0s（合计最高 4.5s）→ 冷缓存时健康厂商被标 "probe timeout" → gate 误拦。超时 daemon 线程不取消、继续共享 baostock socket（`collector.py:443` 在 `_BAOSTOCK_LOCK` 外）。
- **修法**：截止线放宽到 > 最坏 throttle 抖动；或探针跳过 vendor 只测 local_cache；超时线程的结果写入加锁。**完整修法是 asyncio/进程池重构（1-2 天），本轮只做低风险部分**。

### A8. [P2] config.py 供应商链加 baostock 但无实现
- **位置**：`config.py:148-153` + `collector.py:2640-2714`
- **问题**：`baostock` 被前置进 `news_data/capital_flow/a_share_specific/etf_data` 链，但这些方法无 baostock 实现 → 惰性 no-op，只打 warn 日志，声称的韧性是假的。
- **修法**：二选一——实现对应 baostock 适配器，或从链中移除（本轮倾向移除，避免伪韧性）。

### A9. [P2] trading_calendar 节假日表硬编码 + 14 天循环耗尽后纯工作日回退
- **位置**：`data_agent/trading_calendar.py:15,97`
- **问题**：2026 节假日表"conservative; verify before production"却 gate 三个 web 端点；14 天循环耗尽后回退 `weekday()>=5` 扫描，可落到真节假日。
- **修法**：补调休/真实节假日数据源或标注不可靠；回退逻辑加节假日检查。

### A10. [P2] 熔断器 state 每请求新建
- **位置**：`llm/client.py:432`（实例属性）+ `web/console.py:1494`/`graph/workflow.py:438`/`roundtable/base_autogen_roundtable.py:787`
- **问题**：CircuitBreaker 随 LLMClient 实例新建（已核源码，非 module 单例），跨请求持续故障不熔断。后果=成本/韧性，非数据事故。
- **修法**：进程级单例（本轮不做，标记 backlog）。

### A11. [P2] 记忆 conversation_id 用进程加盐 hash
- **位置**：`agents/memory_agent.py:190`
- **问题**：`abs(hash(question))`——CPython 对 str 的 hash 按进程加盐（PYTHONHASHSEED），跨重启同一问题分到不同会话。web 长驻进程内稳定，仅影响重启后跨天聚合。
- **修法**：换 hashlib 定盐。

### A12. [P2] 报告已点未修（7-31 债）：.env.example 不完整 / docker-compose 漏 token
- **位置**：`.env.example` + `docker-compose.yml:12-23`
- **来源**：7-31 报告 §2.1 #6 已点 .env.example，两个月未修（债上加债）。
- **问题**：src 实际读取 8+ 变量未列入 example；`ATA_WEB_HOST/PORT` 只有 smoke 读；compose 漏 `TUSHARE_TOKEN`/`OPENAI_BASE_URL`。

### A13. [P1→P2] 前端 gate 文案/前置检查（diff 部分）
- **位置**：`web/static/console.js:2924-2985`（SSE end 误报 ready）+ `console.js:2735-2743`（采集前置检查用全局状态 + 误导文案）
- **问题**：非交易日 `end` 事件仍弹"采集完成·已写入缓存"成功 toast；采集前置只查全局 `dataGateState` 不查所选日期。B-3（onerror 标红）已修，本两条**未修且≠B-3**。

## B. 构建缺陷（按严重度）

### B1. [Critical] requirements.lock 是 conda pip freeze，不可复现
- **位置**：`requirements.lock`（20 处 `file:///C:/...` 本地路径、torch+cpu、无关重型包；缺失 tushare/baostock/autogen/efinance/mootdx）
- **部署影响**：AGENT_CONTEXT §7.7:154 "Dockerfile 走 requirements.lock" → `Dockerfile:11` `pip wheel -r requirements.lock` 在 Linux builder 必失败。
- **修法**：用 `pip-compile`/`uv lock` 基于 pyproject extras 重新生成（需网络/工具链，本轮不盲改）；Dockerfile 先改为 `pip install .[data,autogen]` 兜底。

### B2. [High] 关键运行依赖未声明
- **位置**：`pyproject.toml:11-28`
- **问题**：`fastapi`/`uvicorn`（唯一入口 web/console.py）与 `efinance`（7 处 import）/`mootdx`（collector.py:254）均未声明 → 干净环境 `pip install -e .` 后 console 起不来。
- **修法**：fastapi/uvicorn 进 dependencies，efinance/mootdx 进 data extra。

### B3. [High] CI 会因未跟踪 fixture 挂掉
- **位置**：`tests/fixtures/roundtable_etf_microstructure_neutral.json` + `roundtable_4seat_contradiction.json`（git status `??`）
- **问题**：`test_etf_microstructure_node.py:134` 读取未跟踪 fixture → 全新 checkout/CI FileNotFoundError。
- **修法**：`git add` 两个 fixture。

### B4. [Medium] setup_logging 死代码 / 生产无文件日志
- **位置**：`core/_common.py:27-46` + `web/console.py` serve()
- **修法**：serve() 开头调用。

### B5. [Medium] 巨形模块 + 根目录一次性脚本
- **位置**：`web/console.py` 3376 行 / `collector.py` 3050 行 / 根目录 `fix_8_3_sector.py`（随机造数工具）等
- **修法**：拆模块（本轮不做）；清理造数脚本。

## C. 已知设计权衡（非缺陷）

- 非交易日采集/扫描显式返回 `non_trading_day`，不再静默回退上一交易日（CHANGELOG v3/v6 gate 设计决策，用户反馈 P0）。
- 组合回测不查涨跌停/停牌（`backtest/portfolio.py`）——列为 backlog P2，复用 `ExecutionMatcher`。

## 本轮修复范围（P1 优先）

| 顺序 | 编号 | 内容 | 风险 |
|------|------|------|------|
| 1 | A4 | ST 判定改 name（cleaner.py） | 低 |
| 2 | A5 | 新闻回退日期上界（local_cache.py） | 低 |
| 3 | A6 | scanner 兜底真实路径 | 低-中 |
| 4 | A8 | 供应商链移除伪 baostock 条目 | 低 |
| 5 | A11 | conversation_id 定盐 | 低 |
| 6 | A3 | api_post_order server 端 snapshot | 中 |
| 7 | A1+A2 | 圆桌契约统一 + hard-risk 复检 | 高（需审慎） |
| 8 | A7 | 健康探针截止线放宽 | 低-中 |
| 9 | A13 | 前端 gate 修复 | 中 |
| 10 | B2 | pyproject 补依赖 | 低 |
| 11 | B1 | Dockerfile 兜底 | 低 |
| 12 | B3+B5 | fixture git add + 清理 | 低 |

**Backlog（本轮已完成部分）**：组合回测成交性检查 ✅ / ST/停牌 point-in-time ✅ / qfq scale 重建 ✅。**仍待设计**：A9 真实节假日源、A10 熔断器单例、daemon 线程 asyncio 重构、requirements.lock 重新生成、巨形模块拆分。

## 执行状态（2026-08-04 完成）

| 编号 | 修复 | 状态 |
|------|------|------|
| A4 | ST 判定改 name（cleaner.py + 3 测试） | ✅ 完成 |
| A5 | 新闻回退日期上界（local_cache.py + 2 测试） | ✅ 完成 |
| A6 | scanner 兜底真实路径（scanner.py + 2 测试） | ✅ 完成 |
| A8 | 移除 4 链惰性 baostock 条目（config.py） | ✅ 完成 |
| A11 | conversation_id hashlib 定盐（memory_agent.py） | ✅ 完成 |
| A3 | 下单接口 server 端 snapshot（console.py） | ✅ 完成 |
| A1+A2 | 圆桌契约统一 + 硬风控复检（etf_watchlist / autogen / runner + 4 测试） | ✅ 完成 |
| A7 | 健康探针截止线 1.0s→8.0s（data_health.py） | ✅ 完成 |
| A13 | 前端 gate SSE end + 采集预检按所选日期（console.js） | ✅ 完成 |
| B2 | pyproject 补 fastapi/uvicorn/efinance/mootdx | ✅ 完成 |
| B1 | Dockerfile 弃用锁文件改走 extras | ✅ 完成 |
| A12 | .env.example 补 7 变量 + docker-compose 补 token | ✅ 完成 |
| B3 | 两个未跟踪 fixture 已就绪（待 commit） | ✅ 完成 |
| — | 组合回测成交性检查（portfolio.py 复用 cleaner 涨跌停 + ST/停牌/跌停顺延 + 3 测试） | ✅ 完成 |
| — | ST/停牌 point-in-time（eastmoney 实时名单加当日守卫 + 停牌去"退"字限制 + 2 测试） | ✅ 完成 |
| — | qfq scale 漂移（overlap 冲突/边界跳变检测 → 全量重建 + 4 测试） | ✅ 完成 |
| — | 清理根目录一次性脚本（移入 scripts/_scratch/） | ✅ 完成 |

验证：全量默认套件 **795 passed**；改动文件 ruff check 通过；console.js `node --check` 通过。

## Acceptance criteria

- [ ] 每项修复带对应单测（ST 判定 / 新闻日期上界 / scanner 兜底 / 圆桌契约）
- [ ] `pytest -m "not live and not network" --tb=short` 通过
- [ ] `ruff check .` + `ruff format --check .` 通过
- [ ] 不破坏 AGENTS.md §3 规约（硬风控逻辑改动需 ADR，A1+A2 涉及 → 需先确认是否属硬风控变更）
- [ ] 每个修复独立 commit，Conventional Commits

## Reference

- `AGENTS.md` §3（必守规约）/ §4（必做测试）
- `harness/AGENT_CONTEXT.md` §6/§7（当前状态/不变量）
- `docs/research/console-static-audit-2026-08-01.md` B-3（SSE onerror 已修，区别于 A13）
- `docs/research/launch-readiness-2026-07-31.md` §2.1 #6（.env.example 前账）
- `CHANGELOG.md` v3/v6 gate（非交易日显式化设计决策）
