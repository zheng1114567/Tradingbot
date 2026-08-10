# 钱盾 · 圆桌 · AGENTS 协作规约

> **本仓库的入口规约**，给 AI Agent（Claude / Codex / Cursor / Mavis）和人类开发者共同阅读。
> 写、改、审任何东西之前，请先读完本文。

## 0. 项目一句话

A 股板块 ETF 智能分析系统。基于 LangGraph 1.x + LangChain 1.x + FastAPI，多智能体（生产 Agent + 圆桌 5 角色）盘后生成观察池，三层硬风控不可覆盖，单租户、不接实盘、研究辅助性质。

## 1. 必读

| 顺序 | 文件 | 用途 |
|------|------|------|
| 0 | [harness/AGENT_CONTEXT.md](harness/AGENT_CONTEXT.md) | **AI Agent / 新人 5 分钟快照**（架构 + 不变量 + 已知坑）|
| 1 | [README.md](README.md) | 项目门面 |
| 2 | [量化交易方案设计.md](量化交易方案设计.md) | 设计文档（52k，权威） |
| 3 | [进度报告.md](进度报告.md) | 已实现 / 待解决 |
| 4 | [docs/LAUNCH.md](docs/LAUNCH.md) | 上线手册 |
| 5 | [docs/API.md](docs/API.md) | API 文档（2026-08 已落地；与端点同步靠 `scripts/audit_frontend_backend_contract.py` + `tests/test_frontend_backend_contract.py`）|
| 6 | [docs/research/launch-readiness-2026-07-31.md](docs/research/launch-readiness-2026-07-31.md) | 上线前整改方案 |

## 2. 架构速记

```
入口层     main.py (薄壳 re-export) / web/console.py (FastAPI, 唯一对外入口)
             │
扫描层     MarketScanner (4 通道) + LocalCache (JSON/Parquet)
             │
数据层     DataAgent (6 阶段：input→raw→cleaned→analysis→payload→final)
             │
决策层     LangGraph supervisor 圆桌 (5 角色) + roundtable/roundtable_engine.py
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
- version 字段：1.0.0 起，破坏性变更 +1.0，向后兼容 +0.1（`0.0.0` 保留给“未发布占位”agent，如 report/approval —— 不调 LLM、不参与生产决策路径；与 `tests/test_specs_v2.py` 的 0.0.0 断言一致）

### 3.4 圆桌规则
- 每个 Agent 第一行必须写 `role=XXX`
- 引用证据必须用 `[ev_xxxxx]` ID
- 不得补造外部数据，缺失必须说"数据不足"
- Risk Manager 只能输出 neutral / downgrade / veto
- ADR-0011 / ADR-0008 v2 规则 18-20：任一 Round 1 evidence Agent 报 `stance=neutral` 且 `data_status=insufficient` → 最终裁定强制 NEUTRAL；NEUTRAL 不参与 consensus，不进入 memory signal_attribution
- **ADR-0018 / ADR-0023（当前生效）**：LangGraph supervisor 圆桌 = Plan-then-Execute 双轮（Market→Event→Analysis→Risk 报告 → collect_round1/force_neutral 数据不足门禁 → Moderator 提问 → 第二轮回应 → 结构化裁定 JSON）；旧单轮路径已物理删除；Moderator 终裁必须含 `final_decision` (RECOMMEND/WATCH/REJECT) + `pressure` (upgrade/neutral/downgrade)；终裁 JSON 缺失/非法 → `RoundtableRunError(error_code="moderator_json_missing")`，由 SSE error 显式暴露。

### 3.5 工具白名单
- 每个 Agent 的工具在 `tool_nodes/registry.py` 注册
- 调用未注册工具 = 拒答
- `collect_round1` 是圆桌 StateGraph 的确定性汇总节点（不是工具），用于合并 `data_status` 并设置 `force_neutral`，触发 NEUTRAL 优先路径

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
- 走 `.github/PULL_REQUEST_TEMPLATE.md`（已写，2026-07-31）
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

- 线上事故：看 `docs/RUNBOOK.md`（已写，2026-08-07）
- 数据异常：看 `docs/research/launch-readiness-2026-07-31.md` § 8
- LLM 失败：自动降级到中性结论 + 标记 `needs_review=True`

## 11. 版本

- 本规约版本：**v1.4**
- 创建日期：2026-07-31
- 最近更新：**2026-08-10**
  - §3.4 / §3.5 修订：当前圆桌口径统一为 LangGraph supervisor + collect_round1/force_neutral；终裁 JSON 缺失/非法走 moderator_json_missing fail-fast（v1.5）
  - §12 修订：**5 角色**（补 verifier）+ 触发词 + handoff 契约（v1.4）
  - §12.1 引用 ADR-0011 NEUTRAL 触发规则（v1.2）
  - §3.5 加 collect_round1 / force_neutral 决策门禁说明（v1.2）
- 下次评审：Phase 1 完成后

---

## 12. Sub-agent 工作流（钱盾 coding team）

> 本节是 AI Agent（Claude / Codex / Cursor）和人类开发者的**协作约定**，
> 不是软建议。sub-agent prompt 的完整定义在 `~/.pi/agent/agents/`（全局），
> 本节只讲"怎么用、何时用、不该用什么"。

### 12.1 五个角色

| Agent         | 中文触发词                                                  | 何时调用                                                   |
|---------------|-------------------------------------------------------------|------------------------------------------------------------|
| `scout`       | 定位 / 找 / 查 / 扫一遍 / 在哪 / 看哪里 / 搜一下           | 动手前需要知道代码长什么样、文件在哪、依赖关系             |
| `architect`   | 设计 / 规划 / 方案 / 怎么改 / 拆解 / 想一下 / 架构 / 思路    | 多文件改动、新 API 设计、触发 ADR 的事项                   |
| `implementer` | 写 / 改 / 实现 / 修 / 加 / 补 / 跑通它 / 落地 / 搞定        | 执行 architect 的 plan；也接受小 ad-hoc 任务（≤ 2 行改动） |
| `verifier`    | 验证 / 跑一下 / 复现 / 为什么报错 / 挂了 / 没通过 / 确认修复 / debug | 跑测试/build、复现 bug、根因分析、确认修复真的生效      |
| `reviewer`    | 审 / 检查 / 看看有没有问题 / 对一下 / 对齐 / PR review       | PR 前 / 实现完成后；审查设计文档也算                        |

完整 prompt 定义：

- `~/.pi/agent/agents/_shared.md` — 6 条共享价值观 + 项目进场规约（每个 agent 都引用）
- `~/.pi/agent/agents/scout.md` / `architect.md` / `implementer.md` / `verifier.md` / `reviewer.md`

### 12.2 推荐工作流

```
                ┌──────────────────┐
                │   coordinator    │  ← 主会话（人类 + 主 AI）
                └────────┬─────────┘
                         │
            ┌────────────┼────────────┐
            ▼            ▼            ▼
        ┌───────┐   ┌──────────┐  ┌──────────┐
        │ scout │ → │ architect│→ │implementer│
        └───────┘   └──────────┘  └────┬─────┘
                                        ▼
                                 ┌──────────┐   ┌──────────┐
                                 │ verifier │ → │ reviewer │
                                 └──────────┘   └──────────┘
```

- **小改动**（typo / 1–2 行 / 纯 doc 改）：**直接调 `implementer`**，跳过 architect
- **多文件 / API 设计 / 触发 ADR**：**必须**走 scout → architect → implementer → verifier → reviewer 全链（最后两步不可省 —— 验证 + 审查过的代码才能算完成）
- **Code review**：调 `reviewer`；两轴审查（Spec 轴 vs Quality 轴）
- **跑测试 / 复现 bug**：调 `verifier`（动态验证）；修复后由 verifier 再验一次（debug 链 verifier → implementer → verifier）

### 12.3 Handoff 契约（每个 agent 的输出是严格 schema）

- `scout` → Files Retrieved / Key Code / Architecture / Gotchas / Start Here / Open Questions
- `architect` → Goal / Deep-Module Decisions / Plan / Verification Plan / Open Questions
- `implementer` → Completed / Files Changed / Commits / **Verification Run（带命令输出，不是"通过"二字）** / Handoff to reviewer
- `verifier` → Reproduction / Verdict（PASS / FAIL / COULD NOT REPRODUCE）/ Root Cause / Token Usage
- `reviewer` → Summary / Spec Compliance / Findings（带 severity）/ Verdict（APPROVE / REQUEST CHANGES / BLOCK）

完整 schema 见各 agent prompt（`~/.pi/agent/agents/*.md`）；缺字段 = handoff 失败，不是"差不多就行"。

**关键纪律**：
- 不要让下游 agent 看不到 handoff
- 不要让上游 agent 在 handoff 里加"自由发挥"段落
- 缺字段 = handoff 失败，不是"差不多就行"

### 12.4 共享价值观（每个 agent 必守）

| #  | 价值观                       | 一句话                                              |
|----|------------------------------|-----------------------------------------------------|
| 1  | Deep modules                 | 接口窄、实现深                                      |
| 2  | TDD when possible            | 先红 → 再绿 → 再重构；refactor 时旧测试要先在并绿    |
| 3  | Evidence before assertions   | 跑过才算数，引用输出不脑补                          |
| 4  | Unknown is OK                | 不知道就说不知道，不补造；`[UNVERIFIED]` 标注猜测   |
| 5  | Bash is read-only by default | 只有 `implementer` 能写（且只能在 plan 范围内）     |
| 6  | Handoff schema is a contract | 严格 schema；缺字段下游不重读上下文                  |

完整版 + 例外见 `~/.pi/agent/agents/_shared.md`。

### 12.5 项目内硬约束（高于 sub-agent prompt）

sub-agent prompt 是通用工程实践，**本项目有以下额外规约不可绕过**：

| 规约                                              | 来源           | sub-agent 必须遵守？                                          |
|---------------------------------------------------|----------------|---------------------------------------------------------------|
| 改 `hard_risk.py` 必须写 ADR                      | §3.1 + §7      | **是**（architect/implementer/reviewer 全部检查）             |
| 圆桌 prompt 改 version 字段                       | §3.4           | **是**（implementer 写入 commit）                             |
| 工具调用必须走 `tool_nodes/registry.py` 白名单    | §3.5           | **是**（reviewer 检查）                                       |
| 不可 push / force-push / merge                    | §6             | **是**（implementer 默认不 push）                             |
| P0-1 disclaimer 不可绕过                          | §7             | **是**（LLM 软风控 + reviewer 双重检查）                      |
| 新增硬风控规则要走 ADR-0020+                      | 见 `docs/research/clarify-hard-risk-rules-2026-08-06.md` | **是**（architect 强约束）                                    |

**冲突解决**：本项目规约 > sub-agent prompt。LLM **不得**用 sub-agent prompt 里的"灵活"措辞覆盖硬风控 / 工具白名单 / push 权限。

### 12.6 不该用 sub-agent 的场景

| 场景                                | 应该用                                          |
|-------------------------------------|-------------------------------------------------|
| 生产环境实时决策                    | LangGraph 路径 + `risk/hard_risk.py`            |
| LLM 软风控                          | `agents/risk_soft.py` + 圆桌                    |
| 硬风控代码生成                      | `risk/hard_risk.py` + ADR 流程                  |
| 数据采集                            | `data_agent/`（sub-agent 不知道数据 schema）    |
| 实时账户 / 撮合                      | `account/` + `execution/`（不在 LLM 决策路径）  |

**核心原则**：sub-agent 只做**研究和工程实现**，不参与**生产决策路径**。

### 12.7 工作流参考实例

参考 `docs/research/clarify-hard-risk-rules-2026-08-06.md` 的端到端跑通：

1. `scout` 定位 `risk/hard_risk.py` 全貌 → 报告
2. `architect` 读 scout 报告，回答 Open Questions → 澄清文档（25.8 KB / 374 行）
3. `reviewer` 审查澄清文档 → REQUEST CHANGES（1 Major + 1 Major + 6 Minor）
4. 主会话按 reviewer 推荐修 6 处 → reviewer 二次 verification-only pass → V3 抓出表格/口诀不一致 → 修完 → APPROVE
5. （待续）`implementer` 实施 G1 fix-now → 10 步 checklist

**关键教训**：
- reviewer 抓 V3 的内部不一致 = **two-pass review 设计的核心价值**（第一轮深度审查，第二轮专门抓回归）
- architect 主动写物理文件（不只是 in-conversation 输出）= senior 级别的判断
- corrections to upstream agent 是健康协作的标志，不是吹毛求疵

---

> **致 AI Agent**：如果你正在读这份文件，请确认你理解了 § 3 的所有规约。在做任何改动前，回到 § 4 和 § 6 确认你的产出符合要求。完成工作后，更新 § 1 中提到的相关文档。
