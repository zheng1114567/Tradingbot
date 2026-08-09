# ADR-0038 · `/api/v1/data/health` 暴露 outcome_summary 字段

- **状态**：Accepted
- **日期**：2026-08-10
- **决策者**：Mavis
- **关联**：[ADR-0030](./0030-data-envelope-pit.md) envelope_summary;
  [ADR-0035](./0035-memory-outcome-resolver.md) outcome_resolver;
  [ADR-0037](./0037-outcome-llm-reflection.md) reflection_writer;
  [量化交易方案设计.md § 十一 技术选型与成本](../../量化交易方案设计.md)

## 上下文

Sprint 0 T8 给 `/api/v1/data/health` 注入了 `envelope_summary` 字段（proxy / legacy
计数）。但 ADR-0035/0037 落地的 `outcome_resolver` 与 `reflection_writer` 的运行
情况没有任何对外观察点：

- 圆桌调用方不知道"上次 outcome_resolver 跑了多少条"；
- 不知道"还有多少 pending 待结算"；
- 不知道"reflection 写了多少 lesson / skip 多少"；
- 没有这层可观测性，**ADR-0037 的 reflection token 成本无法量化**。

## 决策

1. **outcome_summary 字段**（与 envelope_summary 并列）：
   ```json
   "outcome_summary": {
     "pending_decisions": 12,         // 当前 memory JSONL 中 pending=true 条数
     "outcomes_resolved": 87,          // 累计 resolved 数
     "outcomes_unresolved": {
       "missing_trade_date_or_code": 3,
       "no_base_price": 5,
       "no_target_close": 0
     },
     "reflections": {
       "written": 60,
       "parse_failed": 2,
       "skipped_no_llm": 25,
       "skipped_disabled": 0
     },
     "last_resolved_at": "2026-08-10T16:30:00",
     "last_reflection_at": "2026-08-10T16:35:00"
   }
   ```

2. **数据来源**：
   - 扫 `data/results/memory.jsonl`（或配置路径）所有 `kind=decision` 条目；
   - 不调 LLM，不重算 outcome，纯扫描；
   - 文件 I/O 失败 → `outcome_summary: {"error": ...}`，不阻断 health。

3. **实现位置**：`data_agent/outcome_summary.py::compute_outcome_summary()`
   （与 `envelope_summary.py` 同构）。

4. **不动**：
   - 不暴露具体 entry 内容（避免敏感信息泄漏）；
   - 不做 outcome 重算（仅扫描已存数据）；
   - 不接 prometheus（`web/metrics.py` 后续单独 ADR）。

### 替代方案

| 方案 | 否决理由 |
|---|---|
| 在 outcome_resolver / reflection_writer 内累积并写 sidecar | 与 envelope 模式不一致；扫描 JSONL 更轻 |
| 接 prometheus / metrics.py | 范围扩大；当前 health 端点足够 |
| 暴露具体 entry | 隐私 + 体积 |

### 影响

正面：
- 圆桌调用方/运维一眼看到 outcome / reflection 健康度；
- pending 堆积报警（pending_decisions > 100 应 warning）；
- ADR-0037 的 token 成本（基于 reflections.written × 单条 token 数）可估算。

负面：
- 扫 JSONL 每次 health 请求都跑；文件大时（数千条）会慢；
  - 缓解：JSONL 顺序读，~几千条 < 100ms；
  - 缓解：缓存 30s（同 envelope_summary 模式，可选）。

中和：
- 不依赖 outcome_resolver / reflection_writer 修改；
- envelope_summary / outcome_summary 完全独立。

### 需要同步更新的文件

| 类别 | 文件 |
|---|---|
| 新增 | `src/advanced_trading_agent/data_agent/outcome_summary.py` |
| 新增 | `tests/test_outcome_summary.py` |
| 修改 | `src/advanced_trading_agent/web/routers/data.py`（注入 outcome_summary） |
| 文档 | `docs/API.md`（更新 /api/v1/data/health schema） |
| 文档 | `CHANGELOG.md` |

### 测试策略

- `tests/test_outcome_summary.py`：
  - 空 memory 文件 → 全 0；
  - pending / resolved / unresolved 三种 entry 正确计数；
  - reflections.written / parse_failed / skipped 正确分类；
  - 文件 I/O 失败 → 返回 `{"error": ...}`，不抛。

### 监控指标

- outcome_summary 自身作为 health 端点字段暴露；
- 后续可基于 outcome_summary 派生：
  `pending_decisions > 100` → warning；
  `reflections.skipped_no_llm / reflections.written > 0.5` → 提示 LLM 不可用。