# ADR-0037 · Outcome 的 LLM Reflection（"这次决策为什么对/错"）

- **状态**：Accepted
- **日期**：2026-08-10
- **决策者**：Mavis
- **关联**：[ADR-0035](./0035-memory-outcome-resolver.md) deterministic outcome；
  [ADR-0031](./0031-no-proxy-impersonation.md) proxy 旁证；
  [量化交易方案设计.md § 十 Memory 与复盘](../../量化交易方案设计.md)

## 上下文

`agents/outcome_resolver.py`（ADR-0035）已经把 `pending` decision 结算成
`outcome.horizons[]`（raw_return / benchmark_return / excess_return / max_drawdown /
tradable）。但这些数字是 **事实**，不是 **教训**——下次类似情境时，LLM 不能
光看 "excess=-3.2%" 就知道是"事件链条错"还是"资金背离"还是"刚好遇上黑天鹅"。

设计文档 §十承诺了"LLM Judge 判断新记录是 novel / redundant / conflicting"，但
没有实现。本 ADR 落地的就是这个环节：

- 给 `outcome` 已结算的 decision 调一次 LLM，输出 2-4 句纯文本 lesson；
- lesson 注入 `entry.reflection.lesson`；
- 下次 `MemoryStore.get_context(ticker)` 召回时带上 lesson（ADR-0035 已经在用）；
- lesson 写盘是 lazy（每次 build_cache 末尾跑 + ad-hoc CLI）。

## 决策

1. **调用入口**：`agents/reflection_writer.py::write_reflection(entry, llm=None)`
   - 输入：`decision` entry（含 outcome.horizons）。
   - 输出：2-4 句 lesson（中文 plain prose，**禁止 markdown**）。
   - prompt 锁格式：参考 TradingAgents `reflect_on_final_decision`
     （`tradingagents/agents/graph/reflection.py:11-17`），强制短、自然语言，
     不允许 bullet / header。
   - LLM 不可用或返回空 → 写 `lesson=""`、`reflection_status="no_llm"`，
     不抛错。

2. **触发时机**：
   - **build_cache 末尾**（与 outcome_resolver 同位置）：`_safe_run_reflection_writer`
     调一次，扫所有 `pending=false / reflection={}` 的 entries（outcome 已有但
     reflection 未填）。
   - **ad-hoc CLI**：`python -m advanced_trading_agent.cli.resolve_outcomes
     --reflection-only`（CLI 已删，留 entry_points 即可）。
   - **不接 web 端点**：reflection 写入是离线成本，写 API 会让用户等 token。

3. **写盘策略**：
   - 同 outcome_resolver：atomic_write_jsonl 全量重写。
   - 单条失败 → `errors[]` 收集，不阻塞其他。
   - 不调 LLM 时（`ATA_DISABLE_LLM=1` 或无 key）→ 跳过整批，记
     `reflection_status="skipped_no_llm"`。

4. **memory 召回侧增强**（ADR-0035 已有雏形）：
   - `MemoryStore.get_context(ticker)` 已经在 lesson 非空时拼接；
     改：lesson 改成 `f"[{date}] {decision}: excess={exc:.2%} | lesson: {lesson}"`，
     把 outcome 数字也带回去（避免下次看不到绩效还要重算）。
   - 给 `get_context` 加 `include_outcome: bool = False` 参数，**默认 False**
     （圆桌 view 不想看一大堆数字污染 prompt；按需启用）。

5. **reflection schema**（与现有 `reflection_audit.py` 区分）：
   ```json
   {
     "kind": "decision",
     "outcome": {"horizons": [...]},
     "reflection": {
       "lesson": "事件链条太长 (政策→公司→板块), 半衰期高估; 5 日内资金反向流出, 应降级观察。",
       "generated_at": "2026-08-10T16:00:00",
       "model": "qwen-plus",
       "prompt_version": "v1",
       "reflection_status": "ok"  // ok / no_llm / parse_fail
     }
   }
   ```

6. **不动**：
   - `reflection_audit.py`（圆桌中"挑刺"路径，独立）；
   - `memory_summarizer.py`（对话窗口压缩，独立）；
   - outcome_resolver 的 LLM 化（仍 deterministic）。

### 替代方案

| 方案 | 否决理由 |
|---|---|
| 不调 LLM，用规则模板 | "事件链条错" vs "资金背离" vs "黑天鹅" 难用规则区分 |
| 每次 build_cache 全量反思 | token 贵；改成"只反思还没写的"（reflection={}） |
| Web 端点暴露 reflection | 离线成本，写 API 用户等 token 不合理 |
| 复用 reflection_audit.py | 那是"挑刺 prompt"，与"事后总结 lesson"不同 |

### 影响

正面：
- Memory 不只是历史 reasons，而是带 outcome 的实际教训；
- 圆桌 worker 召回时能直接看到 "excess=-3% | lesson: 半衰期高估"；
- `force_neutral` 与 RECOMMEND 的真实后验差异可量化。

负面：
- 每次 reflection 调一次 LLM，~500 tokens × N pending 决策；
- 旧 decision 一次性回填，可能产生大量 token 消耗；用 batch 串行 + rate-limit；
- prompt 必须短小（2-4 句），不能复述 outcome 数字。

中和：
- reflection_writer 模块独立，不破坏 outcome_resolver；
- `ATA_DISABLE_LLM=1` → 全跳过；
- build_cache 末尾调用失败 → log warning，不阻塞 build_cache。

### 需要同步更新的文件

| 类别 | 文件 |
|---|---|
| 新增 | `src/advanced_trading_agent/agents/reflection_writer.py` |
| 新增 | `tests/test_reflection_writer.py` |
| 修改 | `src/advanced_trading_agent/data_agent/build_cache.py`（末尾调 reflection_writer） |
| 修改 | `src/advanced_trading_agent/agents/memory_agent.py`（get_context 默认值） |
| 文档 | `CHANGELOG.md` |
| 文档 | `harness/AGENT_CONTEXT.md §7.7` |

### 测试策略

- `tests/test_reflection_writer.py`：
  - LLM mock 返回 "lesson 文本" → entry.reflection.lesson = "..."；
  - LLM 返回空 → reflection_status="parse_fail"；
  - LLM 抛错 → reflection_status="no_llm"；
  - 单条失败不阻塞；
  - LLM disabled 路径 → reflection_status="skipped_no_llm"；
  - prompt 模板不超 1500 字符；
  - prompt 锁死格式（不允许 markdown / bullet）。

### 监控指标

- `reflection_written_total{outcome=success|failure}`；
- `reflection_skipped_total{reason=no_llm|parse_fail|disabled}`；
- `reflection_token_cost_total`。