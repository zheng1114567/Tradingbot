# 钱盾 · 圆桌 · AGENTS 协作规约

> **本仓库的入口规约**，给 AI Agent（Claude / Codex / Cursor / Mavis）和人类开发者共同阅读。
> 写、改、审任何东西之前，请先读完本文。

## 0. 项目一句话

A 股板块 ETF 智能分析系统。基于 LangGraph 1.x + LangChain 1.x + FastAPI，多智能体（12 Agent + 圆桌 7 角色）盘后生成观察池，三层硬风控不可覆盖，单租户、不接实盘、研究辅助性质。

## 1. 必读

| 顺序 | 文件 | 用途 |
|------|------|------|
| 0 | [harness/AGENT_CONTEXT.md](harness/AGENT_CONTEXT.md) | **AI Agent / 新人 5 分钟快照**（架构 + 不变量 + 已知坑）|
| 1 | [README.md](README.md) | 项目门面 |
| 2 | [量化交易方案设计.md](量化交易方案设计.md) | 设计文档（52k，权威） |
| 3 | [进度报告.md](进度报告.md) | 已实现 / 待解决 |
| 4 | [docs/LAUNCH.md](docs/LAUNCH.md) | 上线手册 |
| 5 | [docs/API.md](docs/API.md) | API 文档（待写） |
| 6 | [docs/research/launch-readiness-2026-07-31.md](docs/research/launch-readiness-2026-07-31.md) | 上线前整改方案 |

## 2. 架构速记

```
入口层     main.py (薄壳 re-export) / web/console.py (FastAPI, 唯一对外入口)
             │
扫描层     MarketScanner (4 通道) + LocalCache (JSON/Parquet)
             │
数据层     DataAgent (6 阶段：input→raw→cleaned→analysis→payload→final)
             │
决策层     LangGraph Workflow (15 节点) + AutoGen Roundtable (4 类)
             │
风控层     hard_risk.py (代码层) + soft_risk.py (LLM 软风控)
             │
账户层     account/ (paper account) + execution/ (matcher) + backtest/
             │
记忆层     memory_agent.py (JSONL 延迟反思)
```

## 3. 必守规约（违反需写 ADR）

### 3.1 硬风控不可覆盖
- `risk/hard_risk.py` 是单一事实源
- LLM 不得覆写硬风控判定
- 改硬风控逻辑必须写 `docs/ADR/NNN-xxx.md`

### 3.2 数据处理可复现
- DataAgent 6 阶段顺序固定
- 采集、清洗、因子必须确定性执行
- LLM 只在 tier1/tier2 已就绪后才介入

### 3.3 Agent 必须有 spec
- 每个 Agent 必须在 `agents/specs.py` 注册 `AgentSkillSpec`
- 6 段必填：role_contract / input_contract / boundary_rules / failure_modes / few_shot / reject_phrases
- version 字段：1.0.0 起，破坏性变更 +1.0，向后兼容 +0.1

### 3.4 圆桌规则
- 每个 Agent 第一行必须写 `role=XXX`
- 引用证据必须用 `[ev_xxxxx]` ID
- 不得补造外部数据，缺失必须说"数据不足"
- Risk Manager 只能输出 neutral / downgrade / veto
- ADR-0011 / ADR-0008 v2 规则 18-20：任一 Round 1 evidence Agent 报 `stance=neutral` 且 `data_status=insufficient` → 最终裁定强制 NEUTRAL；NEUTRAL 不参与 consensus，不进入 memory signal_attribution
- **ADR-0018（2026-08-06 生效）**：AutoGen 圆桌 = GraphFlow 双轮 Plan-then-Execute（Market→Event→Analysis→Risk 报告 → Moderator 提问 → 第二轮回应 → 裁定 JSON），**已删除 RoundRobin 单轮圆桌**；Moderator 终裁必须含 `final_decision` (RECOMMEND/WATCH/REJECT) + `pressure` (upgrade/neutral/downgrade)，供 `_is_moderator_final_json` 结构化终止；GraphFlow 失败/未收敛 → 带 `error_code` 的 fallback result（不抛异常，不降级单轮）

### 3.5 工具白名单
- 每个 Agent 的工具在 `tool_nodes/registry.py` 注册
- 调用未注册工具 = 拒答
- `pre_roundtable_evidence` 是 Round 1 后、Round 2 前的确定性 tool_node，用于合并 data_status / degraded dimensions 并触发 NEUTRAL 优先路径

### 3.6 配置分层
- 核心配置：`config.py` 读 env
- 不要把 LLM api_key 提交到 git
- `.env.example` 必须保持完整和最新

## 4. 必做测试

> **约定**：始终用 `.venv` 里的解释器和工具，**不要**用系统 `python` / `pytest` / `ruff`。
> 在 Windows 上 `python` 默认会指向 miniconda 的环境（`ssl` DLL 不可用 → web 起不来）。
>
> PowerShell 一行激活 venv（推荐）：
> ```powershell
> $env:Path = ".\.venv\Scripts;$env:Path"     # Windows
> # source .venv/bin/activate                 # macOS / Linux
> ```

| 用途 | Windows (PowerShell) | macOS · Linux (bash) |
|------|----------------------|----------------------|
| 静态检查 | `ruff check .` | `ruff check .` |
| 格式校验 | `ruff format --check .` | `ruff format --check .` |
| 单测（默认集合）| `pytest -m "not live and not network and not e2e and not slow" --tb=short` | `pytest -m "not live and not network and not e2e and not slow" --tb=short` |
| 单个用例 | `pytest tests/test_<module>.py::test_<case> -v` | `pytest tests/test_<module>.py::test_<case> -v` |
| e2e 烟测 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\smoke.ps1` | `bash scripts/smoke.sh` |

> e2e 烟测脚本同时存在 `scripts/smoke.sh`（Git Bash / Linux / macOS）和 `scripts/smoke.ps1`（PowerShell），跑哪一个取决于 shell，不要混。

## 5. 必写

| 触发 | 写什么 | 位置 |
|------|--------|------|
| 改核心架构 | ADR | `docs/ADR/NNN-xxx.md` |
| 用户可见变化 | CHANGELOG | `CHANGELOG.md` |
| 改端点 | 更新 API 文档 | `docs/API.md` |
| 改部署流程 | 更新上线手册 | `docs/LAUNCH.md` |
| 新加 Agent | 6 段 spec | `agents/specs.py` + `tests/` |
| 新加 API | Pydantic 入参 + 鉴权 + 限流 + 文档 | `web/console.py` |

## 6. 必守的工程实践

### 6.1 Commit
- 走 Conventional Commits：`feat: ...` / `fix: ...` / `refactor: ...` / `docs: ...` / `test: ...`
- 一个 commit 一个目的
- 包含 `Co-Authored-By: Mavis <noreply@minimax.io>` 当且仅当改动来自 Mavis

### 6.2 PR
- 走 `.github/PULL_REQUEST_TEMPLATE.md`（待补）
- 标题：`<type>(<scope>): <subject>`，与 commit 一致
- 描述：为什么 / 改了什么 / 怎么测 / 风险

### 6.3 文档
- 改代码同时改文档
- 中英混排时，中文为主（项目主要服务中文用户）
- 关键代码加 docstring（Google 风格）

## 7. 不要做

| ❌ 行为 | 原因 |
|---------|------|
| 改 `hard_risk.py` 不写 ADR | 硬风控是安全核心，破坏性变更必须可追溯 |
| 加新依赖不更新 `requirements.txt` | 锁文件会飘 |
| 把 LLM api_key 写进代码或 commit | 泄露风险 |
| 绕过 P0-1 disclaimer | 法律风险（研究辅助，不构成交易建议） |
| 改 prompt 不更新 version | 难回滚 |
| 在 `agent_evidence` / `agent_tool_calls` 之外扩展 state schema | 破坏 LangGraph 兼容性 |
| 删除测试 | 哪怕是慢测试 |
| 跳过 pre-commit | 本地过不去 CI 也过不去 |

## 8. 常用命令

> **Web console 是唯一对外入口**。CLI (`python -m advanced_trading_agent.main`) 与
> REPL (`interactive_cli.py`) 已于 2026-07-31 删除（详见
> `docs/research/launch-readiness-2026-07-31.md` § 12）。
>
> **先激活 venv**（见 §4 顶部），下面所有命令都假设解释器是 venv 里的。

| 场景 | Windows (PowerShell) | macOS · Linux (bash) |
|------|----------------------|----------------------|
| 启动 web 控制台 | `python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766` | `python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766` |
| 构建数据缓存 | `python -m advanced_trading_agent.data_agent.build_cache --date 2026-07-15` | `python -m advanced_trading_agent.data_agent.build_cache --date 2026-07-15` |
| 跑默认单测 | `pytest -m "not live and not network" --tb=short` | `pytest -m "not live and not network" --tb=short` |
| 跑单个用例 | `pytest tests/test_<module>.py::test_<case> -v` | `pytest tests/test_<module>.py::test_<case> -v` |
| 静态检查 | `ruff check .` | `ruff check .` |
| 格式化 | `ruff format .` | `ruff format .` |
| 打 wheel | `python -m build --wheel` | `python -m build --wheel` |
| e2e 烟测 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\smoke.ps1` | `bash scripts/smoke.sh` |

### 8.1 Windows 特别注意

1. **永远先激活 venv**，否则 `python` / `pytest` / `ruff` 会落到系统 Python（常见是
   miniconda，环境损坏时 `_ssl` DLL 加载失败，web console 直接 ImportError）。
2. PowerShell 默认不允许运行 `.ps1` 脚本。一次性放行当前用户即可：
   ```powershell
   Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
   ```
3. `bash scripts/smoke.sh` 在 Windows 上需要 Git Bash 或 WSL；PowerShell 用户
   **直接用** `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\smoke.ps1`。
   如果装了 PowerShell 7+（`pwsh` 在 PATH），把上面命令里的 `powershell` 换成 `pwsh` 即可。
4. 后台跑 web 看日志时，建议显式重定向避免和 PowerShell 缓冲打架：
   ```powershell
   python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766 *>&1 | Tee-Object -FilePath web-server.log
   ```

## 9. 关键文件位置

| 类别 | 路径 |
|------|------|
| 入口 | `src/advanced_trading_agent/main.py` |
| Web | `src/advanced_trading_agent/web/console.py` |
| LangGraph | `src/advanced_trading_agent/graph/` |
| Agent | `src/advanced_trading_agent/agents/` |
| Agent spec | `src/advanced_trading_agent/agents/specs.py` |
| 圆桌 | `src/advanced_trading_agent/roundtable/` |
| 风控 | `src/advanced_trading_agent/risk/` |
| 回测 | `src/advanced_trading_agent/backtest/` |
| 数据 | `src/advanced_trading_agent/data_agent/` |
| LLM | `src/advanced_trading_agent/llm/` |
| 账户 | `src/advanced_trading_agent/account/` |
| 撮合 | `src/advanced_trading_agent/execution/` |

## 10. 紧急联系 / 升级路径

- 线上事故：看 `docs/RUNBOOK.md`（待写）
- 数据异常：看 `docs/research/launch-readiness-2026-07-31.md` § 8
- LLM 失败：自动降级到中性结论 + 标记 `needs_review=True`

## 11. 版本

- 本规约版本：v1.2
- 创建日期：2026-07-31
- 最近更新：2026-08-01（§3.4 引用 ADR-0011 NEUTRAL 触发规则；§3.5 加 pre_roundtable_evidence 工具白名单说明）
- 下次评审：Phase 1 完成后

---

> **致 AI Agent**：如果你正在读这份文件，请确认你理解了 § 3 的所有规约。在做任何改动前，回到 § 4 和 § 6 确认你的产出符合要求。完成工作后，更新 § 1 中提到的相关文档。
