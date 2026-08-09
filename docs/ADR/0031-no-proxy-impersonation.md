# ADR-0031 · 数据不得"代理伪装"（no proxy impersonation）

- **状态**：Accepted
- **日期**：2026-08-10
- **决策者**：Mavis
- **关联**：[ADR-0030](./0030-data-envelope-pit.md)；
  [docs/research/2026-08-10-github-benchmark-and-replan.md §三.2](../research/2026-08-10-github-benchmark-and-replan.md)；
  [AGENTS.md § 3.2](../../AGENTS.md) 数据处理可复现；
  [量化交易方案设计.md § 六.1 数据点位锁定](../../量化交易方案设计.md)

## 上下文

### 问题

`data/results/local_cache/northbound_top10_2026-08-10.json` 当前 20 条记录均带
`_source="dragon_tiger"`（龙虎榜 proxy），文件名却仍是 `northbound_top10_*`，
前端 / Market Agent / `data_agent/data_health.py` 不加区分直接当成北向资金。

同类风险点：
1. **`get_capital_flow` 缺源**：当前 effective chain 仅 `local_cache,eastmoney`，
   eastmoney 失败时直接 no_data；如果本地有 akshare 涨停梯队数据被 fallback 写入
   `cap_capital_flow`，但字段名一致，consumer 不知道；
2. **`get_northbound_top10` 配置 `efinance,akshare,eastmoney` 但只注册 `local_cache`**，
   上层路由 trace 写 `missing_impl`，但 cache hit 后 caller 看到的还是"北向"；
3. **`get_sector_rank`**：当所有 vendor 失败时，`local_cache` 可能复用上一交易日
   `sector_rotation.json` 数据但仍以"今日"日期写盘。

### 业务影响

- 圆桌 worker 可能引用"今日北向净流入"做出推荐，实际数据是龙虎榜 → **真实**违反
  §6.1 数据点位锁定（缓存可重用 ≠ 当日可见）；
- 设计文档 § 五 Alpha 来源中"资金确认"硬要"成交额、价格强度和资金指标共同改善，
  而非单一主力净流入"——伪装资金流会让 worker 无法判断该用哪一类口径；
- 未来 ADR 提到 outcome 闭环时，1/3/5/10 日结算若混入 proxy 数据，
  → "归因到错误的信号"风险。

### 范围与不动范围

范围：所有 `data_agent/vendor_router.py` 中注册的 method，包括
`get_daily / get_etf_daily / get_news / get_capital_flow / get_northbound_top10 /
get_sector / get_sector_rotation / get_sector_rank / get_etf_spot / get_st_status /
get_suspended / get_delisting / get_dragon_tiger / get_financial`。

不动：商业源（Tushare Pro）的扩展留 ADR-0034；PIT 框架本身在 ADR-0030。

## 决策

1. **禁止 proxy 假装"真"指标**：
   - 当 `vendor_router` 走的不是 method 首选 vendor 而是 fallback / 复用旧缓存 /
   同源不同 endpoint 时，写盘前必须打 `quality_flags={"proxy"}` + `is_proxy=True` +
   `proxy_reason`（人类可读，例如 `"reused_yesterday_cache"` /
   `"dragon_tiger_proxy_for_northbound"` / `"akshare_uses_eastmoney_upstream"`）。
   - 写盘文件名加后缀：`*_proxy_YYYY-MM-DD.json`（与真数据隔离）；
     既有 2026-08 文件保留不动（backfill 时改文件名 + 加 envelope 标记，
     详见 ADR-0030 影响面）。

2. **Schema 层显式声明**：
   - `data_agent/contracts.py` 新增 `BaseEnvelopeFields` mixin：
     ```python
     class BaseEnvelopeFields(BaseModel):
         is_proxy: bool = False
         proxy_reason: str = ""
         source: str = ""
         source_endpoint: str = ""
         ingested_at: datetime | None = None
         raw_hash: str = ""
         envelope_version: Literal["v1"] = "v1"
     ```
   - 所有 canonical schema（DailyBarRecord / NewsRecord / SectorRecord /
     EtfSpotRecord）继承 `BaseEnvelopeFields`；新增 CapitalFlowRecord /
     RiskStatusRecord / ValuationRecord 同处理。

3. **调用方契约**：
   - `vendor_router.route_to_vendor` 返回值新增 `meta: dict`（与现有
     `route_trace` 并存但语义不同）：
       - `meta.is_proxy: bool`
       - `meta.proxy_reason: str`
       - `meta.independent_upstream_count: int`（用于 `/api/v1/data/health` 报告）
       - `meta.method_data_status: Literal["ok", "degraded", "insufficient", "failed"]`
   - 调用方（DataAgent / scanner / build_cache）必须把 `meta.is_proxy=True`
     的记录**排除出"真实数据"路径**——可以记录到 degraded 维度但不能作为推荐
     证据。worker 看到的 view 不再混入 proxy（market_hotspot `_worker_specs`
     增加 `block_proxy_methods` 默认列表）。

4. **Schema 增量**：在 ADR-0030 之外，**本 ADR 一并落地**（避免 schema 漂移）：
   - `CapitalFlowRecord`：必填 `net_main / net_huge / net_big / net_medium /
     net_small / window`、可选 `source / source_endpoint / is_proxy`。
   - `RiskStatusRecord`：必填 `kind ∈ {st, suspended, delisting, limit_up,
     limit_down}`、`code`、`as_of_date`、可选 `reason / restore_date / is_proxy`。
   - `ValuationRecord`：必填 `code`、`pe_ttm`、`pb`、`ps_ttm`、可选
     `as_of_date / is_proxy`。

5. **前端/Agent 暴露**：
   - `/api/v1/data/health` 响应中独立字段 `proxy_items: list[dict]` 与
     `legacy_items: list[dict]`，不与"真实数据"合并；
   - Market / Event / Analysis worker prompt 头部加一段硬约束：
     "如果数据来自 proxy（is_proxy=true），仅作为旁证，**不能作为**推荐主因"，
     由 `roundtable/skills/*.py` 模板统一注入。

### 替代方案

| 方案 | 否决理由 |
|---|---|
| 在 consumer 端用启发式判断（看 `_source`） | 与 ADR-0019 "失败直接报错"规约矛盾；LLM 容易绕过启发式 |
| 删 `northbound_top10` method | 北向数据是设计文档明确需求；只能合规获取前用 proxy，但必须显式标注 |
| 只在文档写"不要用 proxy" | 当前已实际误导 worker（logger 报 northbound_top10 但内容是 dragon_tiger）；不能光靠规约 |
| 把所有同源 vendor 合并成 1 个 `upstream_family` | 失去"独立上游数量"指标，无法评估冗余 |

### 影响

正面：
- 圆桌 worker 拿到的 view 自动剔除 proxy；
- `/api/v1/data/health` 可视化"假数据"与"真数据"分离；
- ADR-0030 outcome 闭环不会污染归因；
- 与 ADR-0019 失败合同一致：proxy 不能伪装成 ok。

负面：
- 文件名重构（`*_proxy_*.json`）影响 build_cache.py 检索逻辑；
- 5 个新 canonical schema + mixin 要写单测；
- Market worker prompt 加一段可能让上下文 token 多 30-80 字（按 worker 计）。

中和：
- `is_proxy` 字段默认 `False`，无 fallback 行为的 vendor 不需要写盘时填；
- 老缓存文件名改名由 backfill 脚本一次性处理，不改写路径业务语义；
- ADR-0030 已经在范围里，复用 envelope 字段。

### 需要同步更新的文件

| 类别 | 文件 |
|---|---|
| 修改 | `data_agent/vendor_router.py`（写 `meta`） |
| 修改 | `data_agent/contracts.py`（mixin + 3 个新 schema） |
| 修改 | `data_agent/build_cache.py`（文件名 + 写 `is_proxy`） |
| 修改 | `data_agent/scanner.py`（`collect_shared_data` 透传 meta） |
| 修改 | `roundtable/market_hotspot.py`（`_worker_specs` 注入 `block_proxy_methods`） |
| 修改 | `roundtable/skills/{market,event,analysis,risk,moderator}.py`（prompt 加 proxy 旁证约束） |
| 修改 | `web/routers/data.py`（`/api/v1/data/health` 加 `proxy_items`/`legacy_items`） |
| 新增 | `scripts/backfill_envelope.py`（与 ADR-0030 共用，加 proxy 改名） |
| 新增 | `tests/test_proxy_impersonation.py`、`tests/test_contracts_proxy.py` |
| 修改 | `docs/API.md`、`CHANGELOG.md` |
| 修改 | `harness/AGENT_CONTEXT.md §7.6` |

### 测试策略

- `tests/test_proxy_impersonation.py`：
  - 北向 fallback 走 dragon_tiger → 写盘文件名带 `_proxy` + envelope.is_proxy=true；
  - sector_rotation 复用昨日缓存 → 同样标 proxy + reason；
  - route 全部失败 → `meta.method_data_status="insufficient"` 而不是 "ok"；
- `tests/test_contracts_proxy.py`：每个 canonical schema 继承 mixin，
  `model_validate({"...": "..."})` 接受缺省值；
- `tests/test_market_hotspot_proxy.py`：worker view 不含 proxy 字段；
- 全量默认套件必绿。

### 监控指标

- `data_proxy_records_total{method=...}`：proxy 记录数；
- `data_proxy_records_per_run`：单次圆桌触发 proxy 数；>5 应触发警告；
- `data_health_proxy_items_count`（health 端点字段）：与上面一致。