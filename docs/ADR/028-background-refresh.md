# ADR-0028 · 后台数据刷新（启动预热 + 盘后定时）

- 状态：Accepted（2026-08-08）
- 关联：ADR-0027（think-then-act / 注入层）

## 背景

缓存是"提问时懒加载"：`_stream_build_cache_progress` 在 run_roundtable 内触发
`build_cache`，冷启动首问干等 3-6 分钟（SSE 有进度条但 LLM 不动）。行业做法
（vnpy / 聚宽）：启动预热 + 盘后定时刷新。项目定位"盘后生成观察池"，盘后自动
刷新最贴合。

## 决策

1. 新增 `web/background_refresh.py`：
   - **启动预热**：web 启动即 daemon 线程跑一次 `build_cache(trade_date=None)`
     （None → 最近交易日；幂等，缓存热则秒过）。
   - **盘后定时刷新**：线程 60s 循环，当天已过 15:30 且最近交易日当天未刷新过
     → 跑 `build_cache`。预热不标记 `_REFRESHED_DATES`（否则早上启动会吞掉
     当天盘后刷新）；只有盘后 run 才标记。
   - 防并发：模块级 `threading.Lock`；同日期幂等（`_REFRESHED_DATES`）。
   - 失败静默：任何异常 logger.warning，不抛、下个 tick 重试。
   - env `ATA_BACKGROUND_REFRESH`（默认开；测试环境 conftest 设 0）。
2. console.py 加 FastAPI `lifespan` 启动它（不阻塞启动）。

## 明确不做

- **spot 日期回退**：ETF 流动性/折溢价当天没有就是没有（Risk 调
  `get_etf_spot_detail` 核实或真实报缺失），不静默回退到前一日——回退 =
  数据滞后，用户否决。注意：`get_cached_limit_up` / `get_cached_northbound_top10`
  等经 `_nearest_cache_file` 有内置回退（带来源标记），属既有行为，非本 ADR 引入。

## 影响

- 首问冷启动时间消失（预热线程先采）；盘后数据保持新鲜。
- 测试环境 conftest 设 `ATA_BACKGROUND_REFRESH=0`。
- smoke 脚本启动真实服务会触发预热（网络），如需跳过设 env=0。
