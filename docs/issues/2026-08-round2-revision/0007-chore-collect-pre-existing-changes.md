# [0007] 收口 pre-existing 工作树改动（launch-readiness + Phase 0）

- **Type**: housekeeping (vertical slice — 仓库收口)
- **Date**: 2026-08-01
- **Parent**: 仓库当前 working tree 状态（80+ modified + 4 deleted + 30+ untracked 来自 review-round-1 + Phase 0 + launch-readiness 2026-07-31）
- **Depends on**: 0001 (P0 commit 02d3624 — 已完成且独立)
- **Blocks**: 0002 (S1) 启动（working tree 必须 clean 才能保证后续 commit 不被 `git add -A` 误污染）

## What to build

把 working tree 80+ pre-existing 改动按 launch-readiness 2026-07-31 + Phase 0 + review-round-1 规约收口为 **2 个 clean commit** + clean working tree。

**Vertical slice 全要素**：
- **输入**：working tree 不干净（80+ modified + 4 deleted + 30+ untracked）
- **处理**：分类 pre-existing 改动（launch-readiness 删除 / Phase 0 收口）
- **输出**：2 个 clean commit + working tree 干净（除 .gitignore 已覆盖的 runtime 产物）

**Commit 拆解**：

### Commit 1: `chore(launch): 删除 CLI 入口（launch-readiness 2026-07-31 §12）`
- 引用：`AGENTS.md` §8 + `docs/research/launch-readiness-2026-07-31.md` §12
- 13 files deleted：
  - `src/advanced_trading_agent/cli/__init__.py`
  - `src/advanced_trading_agent/cli/_common.py`
  - `src/advanced_trading_agent/cli/analyze.py`
  - `src/advanced_trading_agent/cli/ask.py`
  - `src/advanced_trading_agent/cli/data.py`
  - `src/advanced_trading_agent/cli/main.py`
  - `src/advanced_trading_agent/cli/portfolio.py`
  - `src/advanced_trading_agent/cli/review.py`
  - `src/advanced_trading_agent/cli/scan.py`
  - `src/advanced_trading_agent/cli/sector_etf.py`
  - `src/advanced_trading_agent/cli/strategy.py`
  - `src/advanced_trading_agent/interactive_cli.py`
  - `tests/test_main_cli.py`
- 验收：所有引用 CLI 的文件（`main.py` / `pyproject.toml` / `README.md` / `web/console.py`）不能有 ImportError

### Commit 2: `chore(phase0): 收口 Phase 0 修复 + 评审修订 (review-round-1/2)`
- 引用：`docs/research/launch-readiness-2026-07-31.md` + `docs/research/review-round-1-2026-07-XX.md` + `docs/research/review-round-2-2026-08-01.md`
- 60+ files（按类别）：
  - **配置/工具**：`.env.example`, `.gitignore`, `requirements.lock`, `scripts/install_review_schedule.py`, `scripts/preflight_check.py`, `scripts/smoke.ps1`, `scripts/smoke.sh`, `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `.pre-commit-config.yaml`
  - **文档**：`README.md`, `AGENTS.md`, `docs/ADR/0000-0005` (5 ADR), `docs/API.md`, `docs/CHECKLIST-launch-readiness.md`, `docs/LAUNCH.md`, `docs/issues/`, `docs/mockups/`, `docs/research/`, `harness/`
  - **项目根**：`.github/ISSUE_TEMPLATE/`, `.github/PULL_REQUEST_TEMPLATE.md`, `.github/workflows/smoke.yml`
  - **源代码（modified）**：`account/`, `agents/memory_agent.py`, `agents/report_agent.py`, `backtest/`, `core/`, `data_agent/`, `execution/`, `graph/`, `llm/`, `main.py`, `pipeline.py`, `risk/`, `roundtable/`, `tool_nodes/`, `web/`
  - **源代码（untracked）**：`core/_common.py`, `core/cli_helpers.py`, `web/errors.py`, `web/idempotency.py`, `web/metrics.py`
  - **测试**：`tests/render_hotspot_static.py`, `tests/test_a_share_signals.py` ... `tests/test_workflow.py` (大部分), `tests/test_api_v1.py`, `tests/test_etf_spot_enrichment.py`, `tests/test_health_metrics.py`, `tests/test_llm_resilience.py`, `tests/test_preflight_check.py`, `tests/test_specs_v2.py`, `tests/test_tushare_collectors.py`, `tests/test_web_ui.py`
  - **数据**：`todo.json`
- **runtime 产物不 commit**（要确认在 `.gitignore`）：`web-server.err`, `web-server.out`, `web-server2.out`, `build_cache_2026-07-31.log.err`, `build_cache_2026-07-31_v2.log.err`, `.mavis_state/`, `data/`

## Acceptance criteria

- [ ] Commit 1 `chore(launch): 删除 CLI 入口` 成功，13 files deleted
- [ ] Commit 2 `chore(phase0): 收口 Phase 0 + 评审修订` 成功，60+ files（按类别）
- [ ] `git status` 干净（仅 runtime 产物在 `.gitignore`）
- [ ] **绝对不能动** HEAD commit (02d3624) 及其 11 files
- [ ] 701 tests 仍然通过（`pytest -m "not live and not network" --tb=short`）
- [ ] `ruff check .` + `ruff format --check .` 通过
- [ ] 任何 deleted 引用（cli/* 引用）的 `main.py` / `pyproject.toml` / `README.md` / `web/console.py` 不能有 ImportError
- [ ] `.gitignore` 包含 runtime 产物（`web-server.*`, `build_cache_*.log.err`, `.mavis_state/`, `data/`, `build_cache_*.log.err`）
- [ ] commit message 走 Conventional Commits + `Co-Authored-By: Mavis <noreply@minimax.io>`

## Blocked by

- 0001 (P0 commit 02d3624 已完成且独立)

## Reference

- `AGENTS.md` §8 唯一对外入口
- `docs/research/launch-readiness-2026-07-31.md` §12 (CLI/REPL 删除决策)
- `docs/research/review-round-1-2026-07-XX.md` (Phase 0 收口)
- `docs/research/review-round-2-2026-08-01.md` (Round 2 评审)

## Notes

- **绝对不能动 P0 commit** (02d3624) —— 它是干净的 11 files P0 工作
- **绝对不能 `git add -A`** —— 必须按文件列表精确 add
- **deleted 引用要同步检查**：commit 1 后跑 `pytest -m "not live and not network"` 确认无 ImportError；如果有 ImportError 修复后再 commit 2
- 子 agent 必须**报告**每个 commit 的 `git show --stat HEAD` 输出
- 子 agent 必须**报告**最终 `git status` 输出（应只剩 .gitignore 覆盖项）
- commit 2 可以拆为多个子 commit（config / docs / src / tests）—— 子 agent 决定，但**最多 4 个**（避免 commit history 碎片化）
- 如果 `.gitignore` 已经覆盖 runtime 产物（web-server.* / build_cache_*.log.err / .mavis_state/ / data/），则不需要新增；如果没覆盖，要**先**改 `.gitignore` 单独 1 个 commit，再 commit 2
