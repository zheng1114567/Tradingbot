# ADR-0030 · 数据记录引入统一 `DataEnvelope[T]` + PIT/Provenance 强制

- **状态**：Accepted
- **日期**：2026-08-10
- **决策者**：Mavis
- **关联**：[docs/research/2026-08-10-github-benchmark-and-replan.md §三](../research/2026-08-10-github-benchmark-and-replan.md)；
  [AGENTS.md § 3.2](../../AGENTS.md) 数据处理可复现；§ 3.6 配置分层；
  ADR-0021（日 K 主源切换）；
  ADR-0005（tushare vendor）；
  ADR-0019（圆桌失败直接报错）；
  [docs/ADR/0031-no-proxy-impersonation.md](./0031-no-proxy-impersonation.md)

## 上下文

### 问题（来自 GitHub 横向对比与本地源码审阅）

1. `core/point_in_time.py` 定义了 `PointInTime` / `PointInTimeManifest`，设计文档也要求
   `event_time / available_at / ingested_at / source / vendor_version` 五字段，但生产
   数据流（`data_agent/collector.py`、`local_cache.py`、`vendor_router.py`、`build_cache.py`）
   **没有一处系统落地**：cache record 只有原始字段 + `data_source`；route_trace 只记耗时
   与 `success/no_data`；contracts.py 7 个 canonical schema 中 5 个没有 `as_of_date` 字段。
2. `data/results/local_cache/northbound_top10_2026-08-10.json` 实际被龙虎榜 proxy
   填充却仍以"北向"命名（详见 [ADR-0031](./0031-no-proxy-impersonation.md)）。
3. 多 provider 配置链 ≠ 实际可用：`efinance/akshare/eastmoney` 写在 `config.py`
   `data_vendors`，但 `get_northbound_top10` 的 `_VENDOR_IMPLEMENTATIONS` 只注册了
   `local_cache`，其余三家仅是"配置存在"——前端看不出。
4. 复权/企业行动/`MapFile` 风格 ticker 改名映射（参考 QuantConnect/Lean
   `Common/Data/Auxiliary/MapFile.cs`）当前只做了 qfq 标度检测，**没有**
   PIT 改名前后映射，导致历史回放里"用今天的代码查过去的行情"成为盲点。

### 风险

- 历史回放无法证明"当时真的可见" → ADR §6.1 数据点位锁定的承诺被打破；
- LLM 在缺乏 PIT 边界时可能拿未来数据修正值（参见 design doc §6.1 必须锁死的点位）；
- 数据名字与真实语义不一致直接误导 Market/Event/Analysis/Backtest 四 worker；
- 回测红线（`docs/设计文档 §7.5`：未来数据修正不算有效）当前没有自动化保障。

### 利益相关方

圆桌四个 worker、Memory（outcome 结算依赖 trade_date/event_time 对齐）、Web Console
(`/api/v1/data/health` 需要 `freshness`）、build_cache、smoke 烟测。

## 决策

1. **新增 `data_agent/envelope.py`**：
   - 提供 `DataEnvelope[T]` 泛型 dataclass（用 `Annotated[Any, "payload"]` 或
     `dataclass[field(metadata=...)]`），必填字段：
     `payload: T`、`as_of_date`、`event_time`、`available_at`、`ingested_at`、
     `source` (provider 名)、`source_endpoint` (URL/socket 标识)、`upstream_family`、
     `schema_version`、`vendor_version | None`、`raw_hash` (sha256 摘要)、`quality_flags: set[str]`、
     `is_proxy: bool`、`proxy_reason: str`、`request_id`、`trace_id`。
   - `EnvelopeBatch[T]` 容器，保留 `as_of_date / source / route_trace`。
   - 提供 `from_record()` 工厂方法：自动生成 `ingested_at`、计算 `raw_hash`、根据
     `quality_flags` 推断 `is_proxy`（详见 ADR-0031）。
   - 冻结转换：`to_dict()` / `from_dict()` 必带 `envelope_version`（v1）。

2. **PIT 校验前置**：
   - `data_agent/data_agent.py` 在 `_clean_raw` 阶段对每条 record 执行
     `check_field_availability(env, run_time)`（沿用 `core/point_in_time.py::check_field_availability`）
     并把不可用字段写入 `manifest.critical_missing`。
   - `run_time` 默认来自 `web/console.py::_run_roundtable` 的 `now()`，
     回测模式下由 `backtest/engine.py` 注入（指向"伪 run_time"）。
   - 失败行为：与 ADR-0019 一致 —— 缺关键字段 → `data_status=insufficient`
     → 走 `force_neutral` 路径（已在 §7.4.1 落地），不发推荐。

3. **Provenance 强制**：
   - `vendor_router.py::route_to_vendor` 在写 `route_trace` 时同时填充
     `envelope.source/source_endpoint/upstream_family/vendor_version/raw_hash`。
   - `_upstream_family` 通过 `collector._UPSTREAM_FAMILY` 表查（eastmoney push2、
     akshare 同源、baostock socket、mootdx TCP、tushare HTTP、efinance 同源）。

5. **缓存层升级**：
   - `data_agent/cache_manifest.py` 落盘 manifest 增加 `envelope_version`、
     `ingested_at`、`source_endpoint`、`raw_hash` 四个必填列；
     现有 2026-08 日缓存通过一次性 `backfill_envelope.py` 脚本补字段（缺失
     `raw_hash` 标 `legacy_unknown=true`，**不删除老缓存**）。

6. **MapFile（ticker 改名映射）骨架（不强制上线）**：
   - 新增 `data_agent/security_map.py`，定义 `SecurityIdentityMap` 接口，
     暂留空实现（`_noop_identity_map`），为 ADR-0032 占位（不计入本次 Sprint）。

7. **不改范围**（与 ADR-0030 互补，本 ADR 不触及）：
   - 缓存目录重命名（`data/cache` vs `data/results/local_cache` 仍并行）→ 留 ADR-0033 占位；
   - 商业源（Tushare Pro）改造 → 留 ADR-0034 占位；
   - Schema 增量（fund flow / financial / valuation 等）→ 由 ADR-0031 顺手覆盖。
   - 数据库迁移（PostgreSQL / ChromaDB）→ 不在本次 Sprint。

### 替代方案

| 方案 | 否决理由 |
|---|---|
| 直接把 PIT 字段塞进现有 7 个 Pydantic schema | contract 校验与 PIT 校验耦合，未来加 method 要改两处；DataEnvelope 解耦校验+溯源 |
| 用 `pandas.DataFrame.attrs` 存元数据 | 序列化/反序列化脆弱，且 cache_readiness/health 端点需要 dict 形式 |
| 在 `LocalCache` 之外新建 envelope cache | 双写分裂问题，违反"单一事实源"规约 |

### 影响

正面：
- 数据每个字段都自带"何时可得/谁给的/是不是 proxy"；
- 与 ADR-0031 一起解决 `northbound_top10` 误称；
- 回测红线 6.1 的"available_at > run_time 不可用"自动化落地；
- 为 ADR 后续 outcome 闭环（pending → 1/3/5/10 日结算）提供 trade_date 锚点。

负面：
- 所有 collector / vendor / cache_manifest 文件都要扩字段；
- 一次性 backfill 脚本需维护；
- `route_trace` 字典变大 ~30%，需要把 envelope summary 与 detail 分开写。

中和：
- 字段全部 optional（除 envelope_version / raw_hash / source / ingested_at），
  老缓存 backfill 默认填 legacy_unknown；
- envelope 与 payload **解耦**，下游 consumer（DataAgent / vendor_router / build_cache）
  仍可只读 payload，PIT 校验在 clean/analyze 边界一次性执行；
- 回滚：删 envelope.py，collector 回退到原始 dict 写入；接口破坏面在
  `data_agent/` 内部，未触达 web/API。

### 需要同步更新的文件

| 类别 | 文件 |
|---|---|
| 新增 | `src/advanced_trading_agent/data_agent/envelope.py` |
| 修改 | `data_agent/contracts.py`（schema 加 `envelope` 字段，方法不变） |
| 修改 | `data_agent/data_agent.py`（_clean_raw 接入 PIT 校验） |
| 修改 | `data_agent/vendor_router.py`（route_trace → envelope） |
| 修改 | `data_agent/local_cache.py`（manifest 字段加 envelope_version/raw_hash） |
| 修改 | `data_agent/cache_manifest.py`（落盘 4 列必填） |
| 修改 | `data_agent/build_cache.py`（写 envelope_version=v1） |
| 修改 | `data_agent/collector.py`（_UPSTREAM_FAMILY 表） |
| 新增 | `scripts/backfill_envelope.py`（老缓存一次性补字段） |
| 新增 | `tests/test_envelope.py`、`tests/test_data_pit.py`、`tests/test_backfill_envelope.py` |
| 修改 | `tests/test_contracts.py`（assert envelope_version 写入） |
| 文档 | `CHANGELOG.md`、`docs/API.md`（`/api/v1/data/health` 加 envelope_summary） |
| 文档 | `harness/AGENT_CONTEXT.md` §7.6 数据不变量更新 |

### 测试策略

- `tests/test_envelope.py`：from_record / to_dict round-trip、raw_hash 稳定性、
  legacy_unknown 默认填充；
- `tests/test_data_pit.py`：available_at > run_time → manifest.critical_missing；
 关键字段缺失 → `data_status=insufficient`；
- `tests/test_backfill_envelope.py`：幂等；同一文件二次 backfill 不变更；
- `tests/test_contracts.py`：每个 contract 加 `envelope_version` 单字段；
- 全量默认：`pytest -m "not live and not network and not e2e and not slow"`。

### 监控指标

- `/api/v1/data/health` 增加 `envelope_summary.is_proxy_count`、
  `legacy_unknown_count`、`last_ingested_at`；
- `prometheus`：新指标 `data_envelope_proxy_total{method=...}`、
  `data_envelope_legacy_total`、`data_pit_critical_missing_total{method=...}`。