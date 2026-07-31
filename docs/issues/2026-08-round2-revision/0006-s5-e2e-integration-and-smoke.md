# [S5] e2e 集成 + 4 场景烟测 + memory_agent 归因桶隔离

- **Type**: integration + e2e (验收收口)
- **Date**: 2026-08-01
- **Parent**: `docs/research/review-round-2-2026-08-01.md` 全部评审待办收口
- **Depends on**: 0002 (S1), 0003 (S2), 0004 (S3), 0005 (S4)
- **Blocks**: None（最终验收）

## What to build

W3 收口：4 场景端到端烟测 + 归因桶隔离验证 + 文档同步 + 上线 checklist。

**Vertical slice 全要素**：

1. `scripts/smoke.ps1` + `scripts/smoke.sh`（双平台）— 加 4 场景烟测：
   - 场景 1: industry_quality mapping 缺失（如 512880 中证光伏） → 决策 NEUTRAL
   - 场景 2: etf_microstructure 流动性不足（mock）→ 决策 NEUTRAL
   - 场景 3: 4 席一致看多无矛盾 → 决策 RECOMMEND
   - 场景 4: 4 席矛盾（Hedger 多 + Policy 空）→ 决策 WATCH + contradiction 触发
2. `agents/memory_agent.py`（P0 准备 + S5 验证）— `store_decision` 在 decision=NEUTRAL 时跳过 signal_attribution，仅写 event（用 `decision.neutral_count` + `memory_agent.attribution_skip_count` 指标验证）
3. `web/static/console.js` — 验证 4 态渲染（绿/灰/黄/红，对应 RECOMMEND/NEUTRAL/WATCH/REJECT）
4. `docs/LAUNCH.md` — 更新 W1-W3 排期 + 上线 checklist（增加 NEUTRAL 监控指标）
5. `CHANGELOG.md` — 加 6 issues 全部 feat 条目（按 Conventional Commits）
6. `AGENTS.md` §3.4 — 引用 ADR-0011 + 加 NEUTRAL 触发规则
7. `AGENTS.md` §3.5 — 工具白名单加 pre_roundtable_evidence

## Acceptance criteria

- [ ] `scripts/smoke.ps1` 4 场景全过（用 PowerShell 验证）
- [ ] `scripts/smoke.sh` 4 场景全过（用 bash 验证）
- [ ] `pytest -m "not live and not network and not e2e and not slow" --tb=short` 全过
- [ ] memory_agent: NEUTRAL 决策不写入 signal_attribution（用 `decision.neutral_count` 监控指标验证；30 日 baseline_hit_rate 排除 NEUTRAL）
- [ ] console 4 态渲染（绿/灰/黄/红）UI 截图或 DOM 验证（用 `tests/test_console_render.py` 模拟 DOM 渲染）
- [ ] `ruff check .` + `ruff format --check .` 全过
- [ ] `LAUNCH.md` 加 W1-W3 排期 + NEUTRAL 监控 checklist
- [ ] `CHANGELOG.md` 加 6 条 feat 条目
- [ ] `AGENTS.md` §3.4 + §3.5 引用 ADR-0011 + 加 NEUTRAL 触发规则
- [ ] e2e 烟测脚本可以 `bash scripts/smoke.sh` 一键跑（AGENTS.md §4 验收）
- [ ] `pytest -m e2e --tb=short` 通过（如果 e2e 标记已存在）

## Blocked by

- 0002 (S1), 0003 (S2), 0004 (S3), 0005 (S4)

## Reference

- 全部 4 个 ADR (0008 v2 / 0009 v2 / 0011)
- 5 个 OPEN QUESTIONS 拍板记录（review-round-2-2026-08-01.md §8）
- `AGENTS.md` §4 必做测试 / §8 常用命令 / §6 工程实践
- `docs/LAUNCH.md` 上线流程

## Notes

- S5 是 W3 最后一周，验收 + 文档收口
- 监控指标：NEUTRAL 决策占比期望 < 10%（过高说明数据降级太多）
- e2e 烟测脚本需要 mock akshare + LLM，因为实际数据源和 LLM 在 CI 不可用
- 现有 scripts/smoke.sh / scripts/smoke.ps1 已存在（AGENTS.md §4 提到），S5 是在现有基础上**追加** 4 场景
