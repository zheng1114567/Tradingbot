# ADR-0039 · Outcome / Reflection 调度入口与 build_cache 钩子收尾

- **状态**：Accepted
- **日期**：2026-08-10
- **决策者**：Mavis
- **关联**：[ADR-0035](./0035-memory-outcome-resolver.md)；
  [ADR-0037](./0037-outcome-llm-reflection.md)；
  [ADR-0038](./0038-outcome-summary-health.md)；
  [AGENTS.md § 4.1](../../AGENTS.md) ruff check 与 pyproject scripts

## 上下文

ADR-0035 把 `outcome_resolver` 写好了，ADR-0037 把 `reflection_writer` 写好了，
但触发位置只有 "build_cache 末尾"（`build_cache.py::_safe_run_outcome_resolver`）。
还差三件事：

1. reflection_writer 在 build_cache 末尾**未挂载**（ADR-0037 列了 TODO）；
2. **ad-hoc CLI 入口**（运维/手动补算场景）缺失；
3. **调度器钩子**（cron / systemd / 内置定时器）目前不在本 ADR 范围。

本 ADR 把 1 + 2 落地。

## 决策

1. **build_cache 末尾追加 reflection_writer 钩子**：
   ```python
   _safe_run_reflection_writer(cache_dir)
   ```
   与 `_safe_run_outcome_resolver` 同结构（best-effort, 异常吞, log warning）。

2. **ad-hoc CLI 入口**（轻量, 不引入新依赖）：
   - 模块入口 `advanced_trading_agent.cli.outcome_jobs`：
     - `python -m advanced_trading_agent.cli.outcome_jobs resolve` —— 跑 outcome_resolver
     - `python -m advanced_trading_agent.cli.outcome_jobs reflect` —— 跑 reflection_writer
     - `python -m advanced_trading_agent.cli.outcome_jobs all` —— 两个都跑（默认）
   - 复用 `MemoryStore() / DailyStore(cache_dir)`，无需 web 启动；
   - 与 `console_scripts` 注册入口解耦（之前 CLI 全砍了，但模块入口保留）。

3. **pyproject.toml scripts** 注册：
   ```toml
   [project.scripts]
   ata-outcomes = "advanced_trading_agent.cli.outcome_jobs:main"
   ```
   安装后可直接 `ata-outcomes resolve` / `reflect` / `all`。

4. **暂不接**：
   - **cron / systemd**（留 ADR-0040）；
   - **后台守护线程**（与现有 web process 隔离，不在本 ADR）；
   - **Prometheus 指标**（走 ADR-0038 outcome_summary 端点）。

### 替代方案

| 方案 | 否决理由 |
|---|---|
| 起新 web 端点 `/api/v1/memory/resolve` | 用户等 token 不合理（ADR-0037 已说过）；ad-hoc CLI 足够 |
| 用 APScheduler / Celery | 重依赖；cron / systemd 已经够用 |
| 接到现有 `/api/v1/data/cache/refresh` 后 | 与 build_cache 耦合；分开更清晰 |
| 在 web 启动时自动跑 | 用户冷启动慢；改 ad-hoc 触发 |

### 影响

正面：
- 运维可手动补算 outcome / reflection；
- reflection_writer 在 build_cache 末尾自动跑（与 outcome_resolver 串联）；
- 整套闭环可在本地/容器/开发机独立运行，不依赖 web。

负面：
- 旧 CLI 已删（AGENTS.md § 8 v7），新 CLI 是模块入口（`python -m`），
  需文档告知用户。

中和：
- 模块入口不引入新依赖，纯 stdlib；
- 与 build_cache 钩子同步：异常吞、不阻断。

### 需要同步更新的文件

| 类别 | 文件 |
|---|---|
| 新增 | `src/advanced_trading_agent/cli/outcome_jobs.py` |
| 新增 | `tests/test_cli_outcome_jobs.py` |
| 修改 | `src/advanced_trading_agent/data_agent/build_cache.py`（末尾调 reflection_writer） |
| 修改 | `pyproject.toml`（注册 `ata-outcomes` script） |
| 文档 | `CHANGELOG.md` |
| 文档 | `harness/AGENT_CONTEXT.md § 7.7` |
| 文档 | `docs/LAUNCH.md § 2.4`（CLI 启动脚本示例） |

### 测试策略

- `tests/test_cli_outcome_jobs.py`：
  - `resolve` 子命令调用 `resolve_pending_outcomes`；
  - `reflect` 子命令调用 `write_reflections`（mock LLM）；
  - `all` 串行执行两个；
  - 未知子命令 → SystemExit 2；
  - 与 build_cache 集成 smoke：调用 `_safe_run_reflection_writer` 不抛。

### 监控指标

- 走 ADR-0038 outcome_summary 端点（written / parse_failed / skipped 计数）；
- 未来可加 `outcome_jobs_invoked_total{command=resolve|reflect|all}`（留 ADR-0040）。