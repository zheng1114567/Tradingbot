# ADR-0035 · Memory outcome 闭环：pending decision 的 1/3/5/10 日 deterministic 结算

- **状态**：Accepted
- **日期**：2026-08-10
- **决策者**：Mavis
- **关联**：[docs/research/2026-08-10-github-benchmark-and-replan.md §五.3](../research/2026-08-10-github-benchmark-and-replan.md)；
  [AGENTS.md § 3.1](../../AGENTS.md) 硬风控不可覆盖；
  [ADR-0030](./0030-data-envelope-pit.md) DataEnvelope/PIT；
  [ADR-0019](./0019-roundtable-fail-fast.md) 圆桌失败直接报错；
  [量化交易方案设计.md § 十 Memory 与复盘](../../量化交易方案设计.md)

## 上下文

### 问题

`agents/memory_agent.py` 已经在 `store_decision()` 时写入 `pending: true` 占位
（详见 `memory_agent.py:54-110`），但**生产路径没有任何代码回填 `outcome` 字段**。
设计文档 §十承诺的"pending → 1/3/5/10 日 outcome → 超额 → reflection → 下次召回"
四段链路，目前实现只有第一段（写入 pending）。这意味着：

- 历史 decision 的绩效无法计算 → 圆桌"复用相似案例"功能只能复用 reasons
  而不复用 outcome；
- NEUTRAL 与 RECOMMEND 的真实后验差异无法测量 → ADR-0011 的 NEUTRAL 强制路径
  失去校准依据；
- 自我反思（reflection）永远空白 → `store_decision` 写的 `reflection: {}` 占位
  永远不会被填。

### 借鉴

参考 [TradingAgents `_resolve_pending_entries`](https://github.com/TauricResearch/TradingAgents)
（`tradingagents/graph/trading_graph.py:317-339`）的"下次跑时结算上次"模式。但
A 股板块 ETF 没有"同 ticker 下次"概念（板块 ETF 是横截面，每天不同问题），
所以结算触发器必须是**确定性 + 定时 + 数据回写**三件之一：

1. EOD `build_cache.py` 完成后调用（数据已就绪、最稳定）；
2. 每次启动时一次性补算（冷启动）；
3. 单独 cron / 调度器。

本 ADR 选择 (1) + (2)，调度器留 ADR-0037 占位。

### 范围

- 新增 `agents/outcome_resolver.py`：
  `resolve_pending_outcomes(memory_store, daily_store, horizons, benchmark)`。
- `build_cache.py` 在写盘收尾时调一次；
- MemoryAgent 注册 `resolve_pending()` 方法（DRY 封装，不重复 resolver 签名）。

### 不动

- 暂不调 LLM 做 reflection（留 ADR-0037 占位）；
- 暂不接调度器（cron / systemd）；
- 暂不接 ChromaDB / PostgreSQL（仍然 JSONL + 文件缓存）。

## 决策

1. **deterministic only**：本 ADR 只做无 LLM 的 outcome 结算（raw_return /
   benchmark_return / excess_return / max_drawdown / tradable）。
   LLM reflection（"为什么这次决策失败/成功"）留 ADR-0037。
2. **horizons = (1, 3, 5, 10)**：与设计文档 §五.1 一致。
3. **benchmark 默认 `000300.SH`（沪深 300）**：可由调用方覆盖。
4. **写回策略**：
   - 单条 pending 解析失败不阻塞其他条目（`errors[]` 收集）。
   - 用 `atomic_write_jsonl` 把更新后的全量 JSONL 重写。
   - 旧"未到期"的 pending 仍保留 `pending: true`，等下一次结算。
5. **失败语义**：
   - 缺 trade_date / ticker → `outcome.unresolved_reason="missing_trade_date_or_code"`；
   - 缺 base_price（未到交易日）→ `outcome.unresolved_reason="no_base_price"`；
   - 缺 target_close（仍在未来）→ 整条 entry 仍 `pending=true`，等下轮。
6. **接 build_cache**：
   - `build_cache.py` 在主流程末尾（成功或部分成功）调用一次；
   - `daily_store` 通过 `data_agent/daily_store.py::DailyStore` 注入；
   - 任何异常被吞（log warning），不阻塞 build_cache 主流程。
7. **接冷启动**：
   - `data_agent/scanner.py::scan_and_collect` 启动时（已有 cache 时）调一次；
   - 同样吞异常。

### 替代方案

| 方案 | 否决理由 |
|---|---|
| LLM 反思 + 规则混合 | 反射链路长、token 贵；先做 deterministic 闭环拿真实绩效数据 |
| 调度器（cron） cron | 不在本 ADR 范围；ADR-0037 后续处理 |
| ChromaDB / PostgreSQL | 不在本 ADR 范围；JSONL + 文件完全够支撑数千条 decision |
| 按 benchmark 自动切换（行业 ETF → 中证行业指数） | 复杂度高；本 ADR 用沪深 300 兜底 |

### 影响

正面：
- pending decision 在 1/3/5/10 交易日后自动结算 outcome；
- 圆桌召回有真实超额数据可用（不再只有 reasons）；
- `force_neutral` 与 `RECOMMEND` 的后验差异可量化；
- LLM reflection（ADR-0037）有干净 outcome 数据可消费。

负面：
- 首次上线时存量 pending 一次性回填，可能触发大量 `resolve_pending_outcomes`
  调用；用 batch 处理（已有 atomic_write_jsonl）；
- benchmark 默认 `000300.SH` 对行业 ETF 不一定合适（但适合兜底）；
- `_next_trade_dates` 暂不感知 A 股节假日（`_A_SHARE_HOLIDAYS`）；高级调用方
  传 `trading_calendar.resolve_market_trade_date` 即可，本 ADR 不强行耦合。

中和：
- `outcome_resolver` 完全独立模块，可独立 disable（不传 daily_store 即可）；
- 不改 `memory_agent.py` 现有 store 路径（仅新增 `resolve_pending` 包装）；
- build_cache / scanner 接入仅一行。

### 需要同步更新的文件

| 类别 | 文件 |
|---|---|
| 新增 | `src/advanced_trading_agent/agents/outcome_resolver.py` |
| 新增 | `tests/test_outcome_resolver.py` |
| 修改 | `src/advanced_trading_agent/agents/memory_agent.py`（加 `resolve_pending()` 包装） |
| 修改 | `src/advanced_trading_agent/data_agent/build_cache.py`（末尾调一次） |
| 修改 | `src/advanced_trading_agent/data_agent/scanner.py`（scan_and_collect 启动时调一次） |
| 文档 | `CHANGELOG.md` |
| 文档 | `harness/AGENT_CONTEXT.md §7.7` |

### 测试策略

- `tests/test_outcome_resolver.py`：
  - 1d / 3d / 5d / 10d horizon 结算正确（raw / benchmark / excess）；
  - 缺 trade_date / ticker / base_price 走 unresolved 分支；
  - 单条失败不阻塞其他；
  - 写回 JSONL 后 `pending: false`；
  - 内存 `_path = None` → error 收集，不抛。

### 监控指标

- `outcome_resolved_total{horizon=...}`：累计结算数；
- `outcome_unresolved_total{reason=...}`：按 reason 分桶（missing_trade_date_or_code / no_base_price / no_target_close）；
- `outcome_write_failures_total`：atomic_write 失败数；
- `/api/v1/data/health` 新增 `outcome_summary`（待 ADR-0038 实施）。