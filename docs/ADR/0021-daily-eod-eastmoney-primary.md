# ADR-0021: 日 K 盘后主源切换 baostock → 东财 kline HTTP + 缓存覆盖判定收紧

| 字段     | 值                                            |
| -------- | ---------------------------------------------- |
| 状态     | Accepted                                       |
| 日期     | 2026-08-08                                     |
| 类型     | 性能修复型（数据主源切换）                     |
| 影响范围 | `data_agent.collector`, `data_agent.local_cache`, `data_agent.build_cache`, `data_agent.scanner`, `tool_nodes.data_prep_tools`, `config.py` |
| 关联     | §3.2 数据处理可复现; config.py `data_vendors` 2026-08-03 东财 ban 注释; 日志 2026-08-07 22:14-22:19 请求 5-30s |

## 1. 上下文（背景）

### 症状（2026-08-07 实测定量）

- web 端每次请求（SSE 扫描）间隔 5-30s，用户反馈"拿数据要这么久"。
- 实测一次 `MarketScanner.scan_streaming`（cache_only=True）耗时 **11.8s**。
- 逐票 `get_daily` 缓存命中 16-30ms，**缓存未命中（vendor_fetch）1.5-6.4s/只**（baostock socket 串行 + 登录）。
- 603 个 daily parquet 中**只有 29 个覆盖 2026-08-07**，但 `_daily_cache_covers_trade_date` 判定"至少一个覆盖"→ build 判 ready → 22:09 日志 `Local cache hit` **跳过补齐** → 扫描池候选几乎全 miss → 每请求逐票实时抓 baostock。

### 根因链

1. **主源慢**：baostock 是长连接 socket 逐 ticker 查询（实测 2-6s/只），且被 `_serialized_baostock` 全局锁串行化。业界主流（akshare/efinance）用东财 `push2his kline` HTTP，单请求全量，~0.3-0.5s/只，且支持并发。
2. **缓存判定过宽**：`_daily_cache_covers_trade_date` 只要"≥1 个 parquet 覆盖该日"就算 ready → build 从不补齐 → 缓存长期缺当日数据 → 每次请求都 miss 都抓网络。
3. **语义矛盾**：`MarketScanner(cache_only=True)` 走 `route_to_local_cache_only`，但 `get_daily_local` 默认 `allow_online_repair=True` → cache_only 模式下照样偷偷抓网络。
4. **确定性 bug**：`trigger_data_collection` 里 `list(getattr(report, "refreshed", []) or [])` 对 `RefreshReport.refreshed`（bool）执行 `list(True)` → `'bool' object is not iterable` → LLM 触发采集永远失败（22:09:23 日志 warning 即此）。

### 业界对比（ADR 取证：GitHub 源码）

| 项目 | 接口 | 机制 | 单只耗时 |
|------|------|------|---------|
| akshare | 东财 `push2his...kline/get` | 一次 HTTP 全量 K 线 | ~0.2-0.5s |
| efinance | 同东财 kline + multitasking 并发 | 一次请求全量 + 并发 | 500 只 1-2 分钟 |
| baostock（本项目原主源） | socket `query_history_k_data_plus` | 逐 ticker 长连接 | 1.5-6.4s |

## 2. 决策

1. **日 K 盘后主源改为东财 kline HTTP**：新增 `collector.get_daily_eastmoney`（复用项目已有的 ETF 版东财实现 `get_etf_daily_eastmoney` 的辅助函数 `_eastmoney_secid` / `_normalize_eastmoney_kline_rows` / `_http_headers`），注册为 `get_daily` 的 `eastmoney` vendor；`config.data_vendors.market_data` 默认链改为 `local_cache,eastmoney,mootdx,akshare,baostock,tushare`（eastmoney 提到 baostock 前）。**baostock 保留为降级**（东财有反爬波动，实测单请求偶发 RemoteDisconnected）。
2. **`LocalCache.ensure_daily_data` 在线修复主源改东财优先、baostock 降级**：新增 `_fetch_daily_eastmoney` + `_fetch_daily_primary`（try 东财 except → baostock），两处修复调用点切换。
3. **`_daily_cache_covers_trade_date` 收紧为 `DAILY_COVERAGE_MIN=30`**：≥30 个 parquet 覆盖该日才算覆盖，防单文件假 ready 导致 build 跳过补齐。30 = 扫描池规模。
4. **scanner cache_only 语义修复**：`collect_ticker_data` / `collect_shared_data` 的 `get_daily` 与 `get_capital_flow` 传 `allow_online_repair=not self._cache_only`；`get_capital_flow_local` 增加 `allow_online_repair` 参数透传。cache_only=True 时**不再在线修复**（数据完整性由 build_cache 保障）。
5. **`trigger_data_collection` 修 bool bug**：`refreshed` 输出 `bool(getattr(report, "refreshed", False))`；`errors` 加 `isinstance(list, tuple)` 防御。
6. **`_fetch_candidate_daily` 抓取链**：`(get_daily_eastmoney, get_daily_mootdx, get_daily_baostock)`，东财优先。
7. **build 主路径 `_cache_daily_snapshot` 优先东财**：新增并发版 `_cache_via_eastmoney`（ThreadPoolExecutor max_workers=8，HTTP 无单 socket 限制），`_cache_daily_snapshot` 先东财（>0 则短路）再 baostock 再 mootdx。原版 `_cache_via_baostock` 是单 socket 串行（`_BAOSTOCK_CALL_LOCK`），500 只需 16-50 分钟；东财并发同量级 1-4 分钟。

### 替代方案

| 方案 | 否决理由 |
|------|---------|
| 全部换东财、删 baostock | 东财有反爬/断连风险（实测 RemoteDisconnected），单点依赖；保留 baostock 降级更稳 |
| 换 akshare 库（`stock_zh_a_hist`） | 多一个重依赖，且 akshare 内部也是东财接口，绕不开反爬；直接调 HTTP 更轻 |
| 只调 vendor 链不碰 local_cache | `ensure_daily_data` 的修复路径是硬编码 baostock，不走 vendor 链，必须单独改 |
| `_daily_cache_covers_trade_date` 阈值设 100+ | 会导致 build 每次全量重建（5-10 分钟）；30 足够覆盖扫描池 |

## 3. 影响

### 正面

- 缓存 miss 时单只抓取从 2-6s（baostock）降到 ~0.3-2.5s（东财，网络波动内）。
- build 判定正确 → 当日数据补齐 → 扫描全 cache_hit（16-30ms/只）→ 单请求从 11.8s 降到亚秒级。
- cache_only 语义恢复：扫描只用本地缓存，不偷偷打网络。
- LLM 触发数据采集恢复可用。

### 负面 / 风险

- **东财反爬**：实测偶发 `RemoteDisconnected`（000858.SZ 一次）。已保留 baostock/mootdx 降级链；`call_with_vendor_guard` 已有限流/冷却护栏。若东财整段 IP 被 ban（2026-08-03 曾发生 push2 ban），链会自动 fall through，但耗时回退到 baostock 水平——这是可接受的降级而非故障。
- **fqt=1（前复权）**：东财 `fqt=1` 前复权数据，与 baostock `adjustflag="2"`（前复权）一致；`_merge_daily_frames` / `_scale_changed` 的 qfq 重标度保护继续生效。
- `get_capital_flow_local` 签名加 `allow_online_repair` 参数——向后兼容（默认 True）。

### 中和 / 回滚

- 改 `config.data_vendors.market_data` 链顺序即可切回 baostock 优先，无需改代码。
- `local_cache._fetch_daily_primary` 中 try/except 降级逻辑独立成方法，回滚只改一行。

### 需要同步更新的文件

- `CHANGELOG.md`（本次更新）
- `config.py` 注释（已加 2026-08-08 说明）
- 本文档即 ADR 记录

### 测试策略

- `tests/test_akshare_collectors.py`：`get_daily_eastmoney` mock 单测（成功 + 写透缓存）
- `tests/test_local_cache.py`：东财优先 / 东财失败降级 baostock / 现有 repair 测试适配
- `tests/test_build_cache_gaps.py`：1/29 → gap、30 → ready 阈值测试
- `tests/test_scanner.py`：cache_only=True/False 时 allow_online_repair 传递
- `tests/test_data_prep_tools.py`：refreshed bool / errors 防御
- 全量默认套件：`pytest -m "not live and not network and not e2e and not slow"` → **770 passed**

### 监控指标

- 单请求扫描耗时（web SSE `elapsed_ms`）：目标 < 2s（全 cache_hit）。
- `daily_parquet` gap 频率：build 后应消失。
- 东财失败降级 warning（`Eastmoney daily fetch failed ... falling back to baostock`）频率：若单日 > 30% 需评估主源健康度。
