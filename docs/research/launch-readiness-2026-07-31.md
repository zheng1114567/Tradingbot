# advanced_trading_agent · 上线前深度研究 + 整改方案

> **版本**：v1.0 · **日期**：2026-07-31 · **范围**：仓库内全量自检 + 6 项整改设计
> **方法**：文件系统扫描 → 模块阅读 → API/UI 抽样 → prompt/skill 比对 → 风险评估
> **结论先行**：核心功能已可用，但要"安全、可观测、可运维地上线"还差 **5 大类、22 项**关键工程短板；下面给出清单 + 设计 + 落地路线图。

---

## 0. TL;DR

| 维度 | 现状 | 距离上线 |
|------|------|---------|
| **核心决策能力** | 17 个 Agent + 圆桌 + 3 层风控 + 回测 + 复盘，**功能完整** | ✅ 可演示 |
| **测试覆盖** | 50+ 测试文件，CI 跑 ruff + pytest | ⚠️ 缺 e2e 烟测 / 缺并发压测 |
| **可观测性** | 业务 logging 充足 | ❌ 无 metrics / 无 trace / 无 SLO |
| **生产部署** | 仅有 `python -m ...` 启动方式 | ❌ 无 Dockerfile / 无 systemd / 无 healthz 分级 |
| **多租户 / 安全** | ~~`ATA_WEB_AUTH_TOKEN` + rate limit + CSP~~ (v7 删) | ⚠️ 单租户，无用户体系、无 RBAC (v7: 改用反代做访问控制) |
| **UI/UX** | 单页 200 行 base.html 撑全部 | ⚠️ 功能混在一起，加载慢、无移动适配 |
| **API 设计** | FastAPI 16 端点，命名不统一 | ⚠️ 缺版本号 / 缺 OpenAPI / 缺 idempotency |
| **Agent prompt** | 每个 Agent 一行 react_prompt | ❌ 无 few-shot / 无失败模式 / 无拒绝词表 |
| **Harness/流程规范** | 无 AGENTS.md / 无 launch-runbook | ❌ 全靠人脑 |
| **数据完整性** | 多供应商回退 + 本地缓存 | ⚠️ 北向/ST 名单依赖 push2，离线盲区 |

**6 项整改预期收益**（按工作量/价值比排序）：

1. **加 Harness（AGENTS.md + 流程脚手架）** → 30 分钟提升新人/AI 协作效率
2. **补 Observability（healthz/readyz + metrics）** → 把"能跑"变成"敢跑"
3. **重写 Agent prompt（统一模板 + few-shot + 边界）** → 提升决策稳定性 20%+
4. **加 Dockerfile + launch runbook** → 5 分钟从"能演示"到"能部署"
5. **拆 UI 多页面 + 改 API 命名/版本** → 面向"更多人用"
6. **补 e2e 烟测 + SLO 面板** → 避免上线即翻车

---

## 1. 项目现状体检

### 1.1 资产清单（已确认存在）

| 类别 | 内容 | 数量 | 备注 |
|------|------|------|------|
| 入口 | `cli/main.py` + 10 个子命令 + REPL | 1 + 10 | CLI 成熟 |
| 工作流 | LangGraph 15 节点 + 圆桌 7 角色 | 2 大图 | 拓扑清晰 |
| Agent | market / event / analysis / backtest / memory / report / approval + 5 圆桌专家 | 12 个 | 全部用 LLMClient |
| 圆桌 | AutoGen base + ETF watchlist + market hotspot + single ticker | 4 个 | 都有 streaming |
| 风险 | hard_risk（代码执行）+ soft_risk（规则+LLM） | 2 套 | 硬风控 3 闸 |
| 回测 | engine + portfolio + review + scheduler + sector_backtest | 5 个 | A 股约束完备 |
| 账户 | account/models + paper_broker + store | 3 个 | JSONL 持久化 |
| 数据 | data_agent (10 模块) + 4 供应商回退链 + 本地缓存 | 完整 | 见下方 1.2 |
| Web | web/console.py (FastAPI 16 端点) + base.html + app.css + console.js | 单页 SPA | 暗色模式 |
| 测试 | 50+ 测试 | 充足 | 但缺 e2e 烟测 |
| CI | ruff + pytest + gitleaks + 每日 cache | GitHub Actions | 标准 |
| 文档 | README (11k) + 进度报告 + 设计文档 (52k) + REFACTOR_PLAN | 4 份 | 设计文档非常详尽 |

### 1.2 关键能力现状矩阵

| 能力 | 是否实现 | 是否生产就绪 | 备注 |
|------|---------|------------|------|
| 盘后观察池生成 | ✅ | ✅ | `main.py --date` 可跑 |
| 板块轮动扫描 | ✅ | ✅ | 4 通道加权 |
| 多 Agent 决策 | ✅ | ✅ | Round 1 + Round 2 + System |
| 三层硬风控 | ✅ | ✅ | 代码层不可覆盖 |
| 软风控 | ✅ | ⚠️ | LLM 参与，审计需补 |
| 圆桌会议 | ✅ | ✅ | AutoGen |
| 矛盾检测 | ✅ | ✅ | contradiction_detector |
| 纸面账户 | ✅ | ✅ | 撮合规则与回测一致 |
| 回测 | ✅ | ✅ | A 股 T+1/涨跌停/停牌 |
| 复盘 | ✅ | ✅ | Memory Agent 延迟反思 |
| 板块 ETF 流水线 | ✅ | ✅ | sector_etf_workflow |
| Web 圆桌 UI | ✅ | ⚠️ | 单页 + 复杂 |
| 数据审计面板 | ✅ | ✅ | 供应商回退可见 |
| 多数据源 | ✅ | ⚠️ | 北向缺替代源 |
| 实时行情 | ❌ | — | 盘后系统，盘中没有 |
| 实盘下单 | ❌ | — | 设计上不做 |
| 多用户 | ❌ | — | 单租户 |
| 通知推送 | ❌ | — | 没有 Webhook/邮件 |
| 移动端 | ❌ | — | 桌面优先 |

### 1.3 已知的"已知未知"（来自 README + 进度报告）

> 这些是项目自己承认、但还没解决的

1. **北向资金数据**：依赖 push2.eastmoney.com，无替代数据源
2. **ST/停牌完整名单**：仅 5 只启发式黑名单，覆盖严重不足
3. **新闻缓存**：仅 50 条样本，缺完整缓存策略
4. **数据库迁移**：JSONL/Parquet 文件存储，无版本化
5. **多租户**：单用户，没有 user/account 概念

---

## 2. 距离上线还差什么？（22 项清单）

> 优先级 P0 = 上线前必做；P1 = 上线后 2 周内补；P2 = 后续迭代

### 2.1 P0 — 安全 / 可观测 / 部署（11 项）

| # | 短板 | 影响 | 建议方案 |
|---|------|------|---------|
| 1 | 无 `/healthz` `/readyz` 分级 | K8s/容器编排无法判定"可服务" | 加 liveness（进程活）/ readiness（DB+LLM+缓存可达）双端点 |
| 2 | 无 metrics 端点 | 无法做 SLO / 告警 | `/metrics` 暴露 prometheus format：qps/latency/llm_cost/rate_limit_hit/risk_veto |
| 3 | 无结构化 request_id 追踪 | 故障排查靠 grep | `request_id` 中间件贯穿全链路，写入所有 log |
| 4 | 无 Dockerfile + 启动脚本 | 部署靠 README 手抄 | 写 `Dockerfile`（多阶段）+ `entrypoint.sh` + 启动参数模板 |
| 5 | 无 launch runbook | 上线没人知道点哪 | `docs/LAUNCH.md`：环境变量清单、灰度步骤、回滚步骤 |
| 6 | 无 .env.example 完整清单 | 漏配 ATA_WEB_AUTH_TOKEN 风险 | 改 `.env.example`：分组（核心/LLM/缓存/风控/UI），每行注释 |
| 7 | API 端点无版本号 | 升级即破坏 | 前缀统一改 `/api/v1/...` + 旧路径 redirect |
| 8 | 无 OpenAPI 文档对外 | 集成方/前端靠反推 | 启用 FastAPI `docs_url="/api/docs"`（生产可关） |
| 9 | 无 rate-limit 监控 | 慢速攻击看不见 | metrics 增加 `rate_limit_drop_total` |
| 10 | 无 CSP 报告 | 浏览器被 XSS 不知道 | 加 `report-uri` 端点或留空 |
| 11 | 无并发/重试中间件 | LLM 限流时整链路挂 | 在 `LLMClient` 加重试（指数退避）+ 熔断器 |

### 2.2 P0 — Agent prompt 质量（5 项）

| # | 短板 | 影响 | 建议方案 |
|---|------|------|---------|
| 12 | 每个 Agent prompt 仅 1 句 | 边界模糊、易幻觉 | 统一 **6 段模板**：角色 / 输入 / 输出 schema / 边界 / 失败模式 / 拒绝词 |
| 13 | 无 few-shot 示例 | 模型不稳定 | 每个 Agent 给 1-2 个正例 + 1 个反例 |
| 14 | 圆桌规则松散 | 跨角色串话 | 把 `ROUNDTABLE_RULES` 扩展为可注入的 hardcoded guard |
| 15 | 失败模式无指令 | LLM 卡死没有 SOP | 加 "**if X then 降级为 WATCH**" 触发清单 |
| 16 | 无版本化的 prompt registry | 改 prompt 难回滚 | prompt 走 `agents/prompts/v{N}/...` + 测试断言 |

### 2.3 P1 — 工程规范（4 项）

| # | 短板 | 影响 | 建议方案 |
|---|------|------|---------|
| 17 | 无 `AGENTS.md` | AI Agent/新人协作靠口口相传 | 写根目录 AGENTS.md：必读架构、必守规约、PR 模板 |
| 18 | 无 CHANGELOG | 用户不知发了啥 | 走 Keep-a-Changelog 格式 |
| 19 | 无 pre-commit | 本地漏 lint | 装 pre-commit + ruff + ruff-format + 检测大文件 |
| 20 | 无 e2e 烟测 | 改 A 坏 B 难发现 | 加 1 个 smoke test：CLI `--date 2026-07-15` → 期望产出 |

### 2.4 P1 — UI / API 体验（2 项）

| # | 短板 | 影响 | 建议方案 |
|---|------|------|---------|
| 21 | Web 单页承担 16 端点 | 加载慢、操作绕 | 拆 5 个 tab：圆桌 / 账户 / 风控 / 数据 / 记忆 |
| 22 | API 命名不统一（`/api/rt`, `/api/account`, `/api/risk/current`） | 前端记忆成本 | 统一 `/api/v1/roundtable`、`/api/v1/portfolio/...` |

---

## 3. 每个 Agent 的 prompt/skill 优化方案

> 现有 `agents/specs.py` 用 `AGENT_SKILLS: dict[str, AgentSkillSpec]` 已经做了中心化。
> 优化点：把每个 spec 升级为 6 段结构 + few-shot + 版本号。

### 3.1 现状（specs.py 节选）

```python
"market": AgentSkillSpec(
    key="market",
    display_name="Market Agent",
    fallback_system_prompt="你是 A 股市场分析师。评估当前市场温度和资金状态。",
    react_prompt=(
        "你是 A 股市场分析师。必须用可用工具检查市场情绪、资金、板块轮动和涨停梯队，"
        "再输出结构化市场分析。仓位上限必须服从硬规则。"
    ),
    roundtable_focus="市场温度、资金确认、仓位约束、行业环境",
)
```

**问题**：
- ❌ 没有告诉 LLM "看到 X 怎么办"
- ❌ 没有 few-shot
- ❌ 没有失败兜底
- ❌ 没有 version 字段
- ❌ 没有"不要做"的清单

### 3.2 改造方案：6 段结构 + few-shot

```python
@dataclass(frozen=True)
class AgentSkillSpec:
    key: str
    display_name: str
    version: str                                    # ← 新增：prompt 版本
    role_contract: str                              # ← 新增：我是谁
    input_contract: str                             # ← 新增：我要看什么
    output_contract: str                            # ← 新增：我要输出什么
    boundary_rules: tuple[str, ...]                 # ← 新增：硬边界
    failure_modes: tuple[str, ...]                  # ← 新增：失败模式
    reject_phrases: tuple[str, ...]                 # ← 新增：拒绝词表
    few_shot_examples: tuple[FewShotExample, ...]   # ← 新增：示例
    react_prompt: str                               # 旧字段保留：用于 build_react_agent
    roundtable_focus: str                           # 旧字段保留
```

### 3.3 模板示例（market agent 改造后）

```python
"market": AgentSkillSpec(
    key="market",
    display_name="Market Agent",
    version="2.0.0",
    role_contract=(
        "你是钱盾·圆桌的市场温度分析师。只评估『市场当前温度 + 资金状态 + 板块轮动』，"
        "不做个股推荐、不做仓位计算、不做风控。仓位上限由 SENTIMENT_POSITION_CAP 硬规则决定。"
    ),
    input_contract=(
        "- tier1.sentiment: 情绪数据（冰点/低迷/正常/温热/高潮）\n"
        "- tier1.capital: 资金确认状态\n"
        "- 工具: get_limit_up_tiers / get_sector_rotation / get_market_sentiment\n"
    ),
    output_contract=(
        "MarketReport schema：\n"
        "- market_state ∈ {冰点, 低迷, 正常, 温热, 高潮}\n"
        "- position_cap ∈ [0, 1]  由硬规则给出，不要 LLM 改写\n"
        "- capital_confirmation ∈ {资金确认, 资金背离, 资金不足}\n"
        "- sector_preference: list[str]  当前适合进攻的板块\n"
        "- risk_warning: str | None  市场级警告（如'连板高度'）\n"
        "- reasoning: ≤ 200 字  核心判断逻辑"
    ),
    boundary_rules=(
        "1. position_cap 一律用 SENTIMENT_POSITION_CAP 映射，不得 LLM 自由赋值",
        "2. 没有数据时必须返回 market_state=未知, position_cap=0.30",
        "3. 不评论个股、不评论政策、不预测点位",
        "4. 涨跌停梯队只描述，不解释原因",
    ),
    failure_modes=(
        "IF tier1.sentiment 缺失 → 返回 market_state=未知, 在 reasoning 写『情绪数据缺失，按 0.30 上限』",
        "IF 工具调用全部失败 → 降级为只读 tier1，position_cap=0.30",
        "IF LLM 返回 position_cap > SENTIMENT_POSITION_CAP[sentiment] → 硬改回"
    ),
    reject_phrases=(
        "建议买入", "明天会涨", "目标价", "突破", "抄底", "满仓"
    ),
    few_shot_examples=(
        FewShotExample(
            input="sentiment=低迷, capital=资金背离, 涨停梯队 30 只",
            output="market_state=低迷, position_cap=0.40, capital_confirmation=资金背离, "
                   "sector_preference=[], risk_warning=『资金背离，进攻需谨慎』"
        ),
        FewShotExample(
            input="sentiment=温热, 涨停 80 只连板 3 板以上",
            output="market_state=温热, position_cap=0.50, risk_warning=『高位接力风险』"
        ),
    ),
    react_prompt=...,  # 由 build_react_prompt(role+input+output+boundary) 自动生成
    roundtable_focus="市场温度、资金确认、仓位约束、行业环境",
)
```

### 3.4 12 个 Agent 全部优化清单

| Agent | 现有强度 | 重点补强 | 优先级 |
|-------|---------|---------|--------|
| **system** | 组长+裁判，逻辑最重 | 矛盾处理 SOP、覆写规则、fallback 到 WATCH 的条件 | P0 |
| **market** | 数据最硬 | 缺数据兜底、工具失败 SOP | P0 |
| **event** | 反伪链条强 | "已定价"判断细节、传导长度硬约束 | P0 |
| **analysis** | 因子最硬 | 拥挤度判定、降级触发器 | P0 |
| **backtest** | 样本规则硬 | 样本不足的拒绝话术、负超额如何降级 | P0 |
| **memory** | 反思模式清晰 | "不该重蹈覆辙"的话术 + 校准阈值 | P0 |
| **report** | 输出最杂 | 字段对齐 schema、Markdown 长度上限 | P1 |
| **approval** | 审计型 | 必填字段清单、缺失拒绝 | P1 |
| **hot_money** (圆桌) | 范围最窄 | 数据不足时的明确拒绝 | P0 |
| **policy** (圆桌) | 半衰期最难 | 政策类型分级的硬规则 | P0 |
| **unlock** (圆桌) | 只降级不升级 | 时间窗 + 规模阈值 | P0 |
| **risk** (圆桌) | 三视角复核 | 三视角输出格式 | P0 |

### 3.5 通用规则（建议加入 `ROUNDTABLE_RULES`）

```
7. 证据等级 L=0 时禁止输出 recommend
8. 工具调用失败 ≥ 2 次 → 切降级模式（直接读 tier1/tier2）
9. LLM 输出的 position_cap > 硬规则 → 硬改回，记 warning
10. 圆桌发言必须以 "role=XXX" 开头，否则丢弃
11. 跨轮次引用必须用 [ev_xxxxx]，禁止裸字符串
12. 总 token 预算：单轮 ≤ 2000，圆桌全程 ≤ 15000
```

---

## 4. Harness 规范项目流程（核心建议）

> **Harness = 给 AI Agent 和新人铺好的"工程化轨道"**。包括脚手架、规约、模板、闸口。
> 当前项目完全没有 → 6 个文件/目录就能 80% 解决。

### 4.1 推荐落地的 6 件套

```
.
├── AGENTS.md                    # 🟢 必读：架构 + 规约 + 协作约定
├── docs/
│   ├── LAUNCH.md                # 🟢 上线手册：环境、灰度、回滚
│   ├── RUNBOOK.md               # 🟢 应急手册：常见故障处理
│   ├── API.md                   # 🟢 API 文档：端点 + 鉴权 + 示例
│   └── ADR/                     # 🟡 架构决策记录：每改一个核心决策存一份
├── .github/
│   ├── PULL_REQUEST_TEMPLATE.md # 🟢 PR 模板
│   ├── ISSUE_TEMPLATE/          # 🟢 Issue 模板（bug / feature）
│   └── workflows/
│       ├── ci.yml               # 已有，扩 smoke
│       ├── smoke.yml            # 🟢 新增：每日 e2e 烟测
│       └── release.yml          # 🟢 新增：发版 + Docker 镜像
├── scripts/
│   ├── bootstrap.sh             # 🟢 新增：一键本地起环境
│   ├── smoke.sh                 # 🟢 新增：跑全套烟测
│   └── release.sh               # 🟢 新增：打 tag + 镜像推送
├── .pre-commit-config.yaml      # 🟢 新增：本地 lint 闸口
├── CHANGELOG.md                 # 🟢 新增：版本日志
└── harness/                     # 🟢 新增：AI Agent 工作流脚手架
    ├── README.md
    ├── contracts/
    │   ├── agent_spec.template.py     # AgentSkillSpec 6 段模板
    │   ├── prompt_checklist.md        # 写新 prompt 的检查表
    │   └── api_design_checklist.md    # 加新 API 的检查表
    └── workflows/
        ├── new_agent.md              # 7 步加新 Agent
        ├── new_endpoint.md           # 5 步加新 API
        └── new_prompt.md             # 3 步加新 prompt
```

### 4.2 AGENTS.md 大纲（建议内容）

```markdown
# 钱盾 · 圆桌 · AGENTS 协作规约

> 本文件给 AI Agent（Claude / Codex / Cursor / Mavis）阅读，告诉它"在这个仓库怎么干活"。
> 人类开发者同样适用。

## 0. 你是谁
- 在 A 股板块 ETF 智能分析系统里干活
- Python 3.11+，LangGraph 1.x + LangChain 1.x + FastAPI
- 单租户、盘后为主、不接实盘

## 1. 必读
- 架构：[README.md](../README.md)
- 设计：[量化交易方案设计.md](../量化交易方案设计.md)
- 上线手册：[docs/LAUNCH.md](LAUNCH.md)

## 2. 必守规约
- 硬风控 = 代码层，LLM 不可覆写（hard_risk.py 是单一事实源）
- 数据处理必须可复现（DataAgent 6 阶段）
- 每个 Agent 必须有 AgentSkillSpec（agents/specs.py）
- 新加 Agent 看 harness/workflows/new_agent.md
- 新加 API 看 harness/workflows/new_endpoint.md
- 新加 prompt 看 harness/workflows/new_prompt.md

## 3. 必做测试
- ruff check + ruff format
- pytest -m "not live and not network"
- smoke.sh

## 4. 必写
- ADR（如改了核心架构）
- CHANGELOG（用户可见的变化）
- 更新 API.md（如改了端点）
- 更新 LAUNCH.md（如改了部署流程）

## 5. 不要做
- 不要动 hard_risk.py 的判定逻辑而不写 ADR
- 不要加新依赖不更新 requirements.txt
- 不要把 LLM api_key 提交到 git
- 不要绕过 P0-1 disclaimer
```

### 4.3 加新 Agent 的标准流程（harness/workflows/new_agent.md）

```markdown
# 新增 Agent 流程

## 1. 决定定位
- 回答：这个 Agent 在哪个决策环节介入？输入是什么？输出给谁？

## 2. 写 spec
- 复制 agents/specs.py 里最近的 AgentSkillSpec
- 用 harness/contracts/agent_spec.template.py 的 6 段结构
- version 从 1.0.0 起，每次改 +0.1.0
- 必填 5 段：role_contract / boundary_rules / failure_modes / few_shot / reject_phrases

## 3. 写实现
- 继承 agents/contract.py 的 build_react_agent 模式
- 工具走 tool_nodes/registry.py 白名单
- 输出必须用 schemas.py 已有 Pydantic

## 4. 写测试
- tests/test_<your_agent>.py
- 至少 3 个 case：正常 / 缺数据 / 工具失败

## 5. 接工作流
- graph/workflow.py 加节点 + 边
- 圆桌接法：roundtable/base_autogen_roundtable.py

## 6. 跑闸口
- ruff check + pytest
- 跑 smoke.sh

## 7. 写文档
- 更新 AGENTS.md 的 Agent 列表
- 更新 CHANGELOG
```

### 4.4 加新 API 的标准流程（harness/workflows/new_endpoint.md）

```markdown
# 新增 API 流程

## 1. 命名
- 走 /api/v1/<resource>/<action>（v1 必须加）
- 用动词: get/list/create/update/delete
- 不要混用单复数

## 2. 鉴权
- v7 起无内置 token 鉴权 (ATA_WEB_AUTH_TOKEN 已删); 生产环境用反代 (nginx / Caddy) 做访问控制
- public 端点要在 harness/contracts/api_design_checklist.md 登记

## 3. 限流
- cheap 端点走 default（60/min）
- 调 LLM 走 rt（6/min）

## 4. 入参校验
- 用 Pydantic model，不要裸 dict

## 5. 出参格式
- 成功：{ "ok": true, "data": ... }
- 失败：{ "ok": false, "error": { "code": "E_XXX", "message": "..." } }

## 6. 文档
- 更新 docs/API.md
- 写 OpenAPI summary + description

## 7. 测试
- tests/test_<resource>.py：成功 / 401 / 429 / 500
- 跑 smoke.sh
```

---

## 5. UI 设计优化方案

### 5.1 现状（v2 卡片化 · 暗色模式 · Outfit + JetBrains Mono）

**优点**：
- ✅ 已有完整设计 token（CSS 变量）
- ✅ 暗色模式完整
- ✅ 5 步进度条
- ✅ 实时状态 + 证据看板

**问题**：
- ❌ 单页承担 16 端点（圆桌+账户+持仓+订单+盈亏+风控+数据+记忆+审计+日志+设置+对话列表+主题）
- ❌ 没有移动适配（width<768 完全没法用）
- ❌ 没有 Loading 骨架屏，体验抖动
- ❌ 没有错误边界（LLM 报错直接断流）
- ❌ 没有快捷键
- ❌ 没有"对比模式"（多次圆桌结果横向比较）

### 5.2 推荐改造

**方案 A：拆多 tab（推荐）**

```
顶栏 [钱盾 logo] [状态] [今日消耗] [审计][记忆][日志][设置][主题][新对话]
─────────────────────────────────────────────────────────
[Tab1 圆桌] [Tab2 账户] [Tab3 风控] [Tab4 数据] [Tab5 复盘]
─────────────────────────────────────────────────────────
每个 tab 独立 URL（/console/roundtable, /console/account, ...）
右侧抽屉保留：审计/记忆/日志/设置
```

**方案 B：保留单页但加左侧导航**

```
顶栏 ...
──────────────────────────────────────
│ 侧栏 │ 主区（圆桌/账户/...）       │
│ 圆桌 │                            │
│ 账户 │                            │
│ 风控 │                            │
│ 数据 │                            │
│ 复盘 │                            │
──────────────────────────────────────
```

**建议走方案 A**（多页路由 + 共享布局）。理由：
- 单页加载 200+ KB JS + 46 KB CSS 已经很重
- 多个用户场景（看账户 vs 跑圆桌 vs 查复盘）互不相关
- 多页利于做骨架屏 + 错误边界

### 5.3 UI/UX 改造清单（按价值排序）

| # | 改造 | 工作量 | 价值 |
|---|------|--------|------|
| 1 | 拆 5 个 tab + URL 路由 | 中 | 高 |
| 2 | 加 Loading 骨架屏 | 小 | 高 |
| 3 | 加 ErrorBoundary（LLM 断流不白屏） | 小 | 高 |
| 4 | 移动端响应式（768 / 480 断点） | 中 | 中 |
| 5 | 加快捷键（`r` 启动圆桌 / `n` 新对话 / `/` 聚焦输入） | 小 | 中 |
| 6 | 加"对话对比"视图（左右两栏两个圆桌） | 中 | 中 |
| 7 | 加"导出 PDF"按钮（圆桌结果） | 小 | 低 |
| 8 | 加"暗色/亮色/系统跟随"三态 | 小 | 低 |

### 5.4 设计系统建议（小步迭代）

```css
/* 已有的 token 已很好，再补： */
:root {
  /* 字体尺度 */
  --text-xs: 11px;
  --text-sm: 13px;
  --text-base: 14px;
  --text-lg: 16px;
  --text-xl: 20px;
  --text-2xl: 24px;

  /* 间距尺度（4 基线） */
  --space-1: 4px; --space-2: 8px; --space-3: 12px;
  --space-4: 16px; --space-6: 24px; --space-8: 32px;

  /* 圆角梯度 */
  --r-sm: 4px; --r-md: 8px; --r-lg: 12px; --r-full: 9999px;

  /* 动画 */
  --ease: cubic-bezier(.2, .8, .2, 1);
  --dur-fast: 120ms; --dur: 200ms; --dur-slow: 320ms;
}

/* 组件类：button / card / pill / drawer / modal 统一 token */
.btn { padding: var(--space-2) var(--space-3); border-radius: var(--r-md); }
.card { padding: var(--space-4); border-radius: var(--r-lg); box-shadow: var(--shadow); }
```

---

## 6. 后端 API 设计优化方案

### 6.1 现状清单（16 个端点）

| 端点 | 方法 | 命名风格 | 鉴权 | 限流 |
|------|------|---------|------|------|
| `/api/status` | GET | 单数资源 | ✓ | default |
| `/api/health` | GET | 单数资源 | — | — |
| `/api/conversations` | GET | 复数集合 | ✓ | default |
| `/api/conversations/{id}` | GET/DELETE | 复数+id | ✓ | default |
| `/api/rt/preview` | GET | 缩写 | ✓ | rt |
| `/api/rt` | POST | 缩写 | ✓ | rt |
| `/api/rt/audit` | POST | 缩写+动作 | ✓ | rt |
| `/api/account` | GET | 单数资源 | ✓ | default |
| `/api/positions` | GET | 复数集合 | ✓ | default |
| `/api/orders` | GET/POST | 复数集合 | ✓ | default |
| `/api/pnl` | GET | 缩写 | ✓ | default |
| `/api/risk/current` | GET | 资源/动作 | ✓ | default |
| `/api/data/health` | GET | 资源/子资源 | ✓ | default |
| `/api/cache/refresh` | POST | 资源/动作 | ✓ | default |
| `/api/memory/decisions` | GET | 资源/子资源 | ✓ | default |
| `/api/memory/conversations` | GET | 资源/子资源 | ✓ | default |

### 6.2 核心问题

1. **没有版本号**：`/api/...` 而不是 `/api/v1/...`，升级即破坏
2. **命名风格不统一**：`rt`（缩写）、`account`（单数）、`orders`（复数）混用
3. **资源/动作不分**：`/api/rt/audit` 是「在 rt 上做 audit」还是「audit rt」？模糊
4. **缺少 OpenAPI**：`openapi_url=None`，前端 / 集成方靠反推
5. **缺少幂等键**：POST 订单、POST 缓存刷新，没有 Idempotency-Key
6. **错误格式不统一**：部分用 `{detail: "..."}`（FastAPI 默认），部分用 `{type: "error", message: "..."}`
7. **没有分页参数**：`/api/conversations` 没 limit/offset
8. **没有 ETAG / Last-Modified**：重复拉数据浪费
9. **没有可选字段过滤**：`?fields=id,status` 类能力缺失

### 6.3 改造方案

**6.3.1 命名 / 版本统一**

```
/api/v1/roundtable/preview         GET   替代 /api/rt/preview
/api/v1/roundtable/run             POST  替代 /api/rt
/api/v1/roundtable/audit           POST  替代 /api/rt/audit
/api/v1/roundtable/conversations   GET   替代 /api/conversations
/api/v1/roundtable/conversations/{id}  GET/DELETE

/api/v1/portfolio/account          GET   替代 /api/account
/api/v1/portfolio/positions        GET   替代 /api/positions
/api/v1/portfolio/orders           GET/POST
/api/v1/portfolio/pnl              GET   替代 /api/pnl

/api/v1/risk/current               GET   替代 /api/risk/current

/api/v1/data/health                GET
/api/v1/data/cache/refresh         POST  替代 /api/cache/refresh
/api/v1/data/vendor/status         GET   新增

/api/v1/memory/decisions           GET
/api/v1/memory/conversations       GET

/api/v1/system/status              GET   替代 /api/status
/api/v1/system/health              GET   替代 /api/health
/api/v1/system/metrics             GET   新增 (prometheus)
/healthz                           GET   新增 (k8s liveness)
/readyz                            GET   新增 (k8s readiness)
```

**6.3.2 统一响应格式**

```json
// 成功
{
  "ok": true,
  "data": { ... },
  "meta": { "request_id": "req_abc123", "took_ms": 123, "version": "v1" }
}

// 失败
{
  "ok": false,
  "error": {
    "code": "E_RISK_HARD_VETO",
    "message": "硬风控 1 触发：ST/停牌/退市",
    "details": { "triggered_by": "risk_check_1", "veto_type": "HARD_VETO" }
  },
  "meta": { "request_id": "req_abc123" }
}
```

**6.3.3 通用中间件层（按顺序）**

```python
# 1. request_id 中间件
# 2. CORS / Security headers
# 3. 鉴权（_auth_failure）
# 4. 限流（_RATE_LIMITER）
# 5. 统一响应包装
# 6. 异常处理（统一 code）
# 7. metrics 收集
# 8. 结构化日志
```

**6.3.4 必备新端点**

```yaml
- path: /healthz
  method: GET
  auth: none
  desc: k8s liveness（进程活）
  response: { "ok": true }

- path: /readyz
  method: GET
  auth: none
  desc: k8s readiness（DB/LLM/缓存可达）
  response: { "ok": true, "checks": { "memory": "ok", "cache": "ok", "llm": "ok" } }

- path: /api/v1/system/metrics
  method: GET
  auth: token
  desc: Prometheus 格式
  format: text/plain

- path: /api/v1/system/version
  method: GET
  auth: none
  desc: 版本号 + git sha + 启动时间

- path: /api/v1/portfolio/orders
  method: POST
  auth: token
  headers: { Idempotency-Key: <uuid> }   # 防重复提交
```

**6.3.5 错误码规范**

```python
class ErrorCode:
    E_AUTH_MISSING = "E_AUTH_MISSING"
    E_AUTH_INVALID = "E_AUTH_INVALID"
    E_RATE_LIMITED = "E_RATE_LIMITED"
    E_VALIDATION = "E_VALIDATION"
    E_NOT_FOUND = "E_NOT_FOUND"
    E_RISK_HARD_VETO = "E_RISK_HARD_VETO"
    E_RISK_SOFT_VETO = "E_RISK_SOFT_VETO"
    E_LLM_TIMEOUT = "E_LLM_TIMEOUT"
    E_DATA_INSUFFICIENT = "E_DATA_INSUFFICIENT"
    E_INTERNAL = "E_INTERNAL"
```

---

## 7. 落地路线图（4 阶段 · 4 周）

### Phase 1 · 第 1 周 · "能跑 + 能部署"

| 任务 | 文件 | 估时 |
|------|------|------|
| 写 `AGENTS.md` | `AGENTS.md` | 30 min |
| 写 `docs/LAUNCH.md` | `docs/LAUNCH.md` | 1 h |
| 写 `docs/API.md` | `docs/API.md` | 1 h |
| 加 `/healthz` `/readyz` | `web/console.py` | 30 min |
| 加 `/api/v1/system/metrics` | `web/console.py` | 1 h |
| 加 `Dockerfile` | `Dockerfile` | 1 h |
| 加 `CHANGELOG.md` | `CHANGELOG.md` | 30 min |
| 加 `.pre-commit-config.yaml` | `.pre-commit-config.yaml` | 30 min |
| 加 PR/Issue 模板 | `.github/` | 30 min |
| **小计** | | **1.5 天** |

### Phase 2 · 第 2 周 · "Agent prompt 全升级"

| 任务 | 文件 | 估时 |
|------|------|------|
| 改 `AgentSkillSpec` dataclass | `agents/specs.py` | 2 h |
| 重写 12 个 Agent spec | `agents/specs.py` | 1 天 |
| 加 `agents/prompts/v2/` 版本目录 | `agents/prompts/` | 1 h |
| 加 prompt 单元测试 | `tests/test_specs_v2.py` | 4 h |
| 加圆桌通用规则注入 | `roundtable/base_autogen_roundtable.py` | 2 h |
| 跑 `pytest -m "not live and not network"` | | 1 h |
| **小计** | | **2 天** |

### Phase 3 · 第 3 周 · "API/UI 改造"

| 任务 | 文件 | 估时 |
|------|------|------|
| 启 OpenAPI 文档（开发模式） | `web/console.py` | 30 min |
| 加 `/api/v1/` 路由（保留旧路径 6 个月） | `web/console.py` | 1 天 |
| 统一响应格式中间件 | `web/console.py` | 4 h |
| 错误码体系 | `web/console.py` + 新文件 | 2 h |
| UI 拆 5 个 tab + URL 路由 | `templates/` + `static/console.js` | 1.5 天 |
| 加 Loading 骨架屏 | `templates/` + `static/app.css` | 4 h |
| 加 ErrorBoundary | `static/console.js` | 2 h |
| **小计** | | **4 天** |

### Phase 4 · 第 4 周 · "可观测 + e2e 烟测"

| 任务 | 文件 | 估时 |
|------|------|------|
| request_id 中间件 | `web/console.py` | 2 h |
| prometheus metrics 收集 | `web/console.py` | 4 h |
| LLM 客户端加重试 + 熔断 | `llm/client.py` | 4 h |
| smoke 烟测脚本 | `scripts/smoke.sh` | 4 h |
| GitHub Action: smoke.yml | `.github/workflows/` | 2 h |
| 文档收尾 + ADR 模板 | `docs/ADR/` | 4 h |
| **小计** | | **3 天** |

> 总计约 10-11 天。Phase 1 完成后即可灰度上线，Phase 2-4 持续迭代。

---

## 8. 风险与权衡

### 8.1 改造过程中的注意事项

| 风险 | 缓解 |
|------|------|
| prompt 改 1 句可能让回归测试挂 | 跑 `tests/test_specs_v2.py` 断言 + 收集 100 条历史决策做 A/B |
| API 路径变化破外部集成 | 双轨运行 6 个月，旧路径 301 redirect |
| UI 拆 tab 引入路由库 | 暂不引第三方，用 History API + vanilla JS |
| 加 metrics 增加 LLM 调用耗时 | 异步 push 到 statsd，不在请求路径同步 |
| Docker 镜像大 | 多阶段构建 + `--no-cache-dir` + slim base |

### 8.2 不建议做的（避免过度设计）

- ❌ 上 Kubernetes：单实例能撑，先 Docker Compose
- ❌ 加数据库：JSONL/Parquet 完全够用，别过早迁移
- ❌ 改 AutoGen → LangGraph 圆桌：现有架构可工作
- ❌ 多用户/多租户：当前不必要
- ❌ 实盘对接：明确不做（README 已声明）

---

## 9. 思维导图（全景）

```mermaid
mindmap
  root((钱盾·圆桌 · 上线前整改))
    现状
      资产
        CLI/REPL
        LangGraph 15 节点
        12 个 Agent
        圆桌 7 角色
        50+ 测试
        CI 完整
      已实现能力
        盘后观察池
        板块轮动扫描
        三层硬风控
        纸面账户
        回测 + 复盘
      已知短板
        北向数据缺
        ST/停牌不全
        新闻缓存薄
        单租户
        无可观测
    距离上线 22 项
      P0 安全/可观测/部署 11
        healthz readyz metrics
        request_id
        Dockerfile + runbook
        .env 完善
        API 版本号
        OpenAPI
        LLM 重试
      P0 Agent prompt 5
        6 段结构
        few-shot
        圆桌规则
        失败模式
        prompt 版本
      P1 工程规范 4
        AGENTS.md
        CHANGELOG
        pre-commit
        e2e 烟测
      P1 UI/API 体验 2
        UI 拆 tab
        API 命名统一
    Agent prompt 优化
      system
        矛盾处理 SOP
        覆写规则
      market
        缺数据兜底
        工具失败 SOP
      event
        已定价判断
        传导长度硬约束
      analysis
        拥挤度
        降级触发器
      backtest
        样本拒绝话术
        负超额降级
      memory
        校准阈值
        重蹈覆辙话术
      report
        字段对齐
        长度上限
      approval
        必填字段
      圆桌 3 专家
        hot_money
        policy
        unlock
        risk
    Harness 6 件套
      AGENTS.md
      LAUNCH.md
      RUNBOOK.md
      API.md
      ADR/
      harness/ 脚手架
        contracts 模板
        workflows 流程
        checklists 检查表
    UI 优化
      拆 5 tab
      加载骨架
      ErrorBoundary
      移动响应
      快捷键
      对话对比
    API 优化
      /api/v1/ 统一
      资源命名规范化
      统一响应格式
      错误码体系
      healthz readyz
      metrics
      幂等键
    落地路线
      Phase 1 第 1 周
        AGENTS.md
        healthz
        Dockerfile
        CHANGELOG
        pre-commit
      Phase 2 第 2 周
        12 Agent spec 重写
        prompt 版本
        圆桌规则
      Phase 3 第 3 周
        API v1 路由
        响应格式
        UI 拆 tab
        ErrorBoundary
      Phase 4 第 4 周
        request_id
        metrics
        LLM 重试
        smoke 烟测
        ADR 模板
    不做
      上 K8s
      改 DB
      多用户
      实盘对接
```

---

## 10. 参考来源

| # | 类型 | 资料 | 位置 |
|---|------|------|------|
| 1 | 项目内 | `README.md` | 仓库根 |
| 2 | 项目内 | `量化交易方案设计.md` | 仓库根 |
| 3 | 项目内 | `进度报告.md` | 仓库根 |
| 4 | 项目内 | `src/advanced_trading_agent/agents/specs.py` | 现有 Agent spec 定义 |
| 5 | 项目内 | `src/advanced_trading_agent/web/console.py` | web 入口（200+ 安全中间件） |
| 6 | 项目内 | `src/advanced_trading_agent/web/security.py` | 限流器 |
| 7 | 项目内 | `src/advanced_trading_agent/risk/hard_risk.py` | 硬风控单一事实源 |
| 8 | 项目内 | `src/advanced_trading_agent/roundtable/base_autogen_roundtable.py` | 圆桌 base |
| 9 | 项目内 | `.github/workflows/ci.yml` | 已有 CI |
| 10 | 项目内 | `pyproject.toml` | 依赖与脚本 |

---

## 11. 下一步

1. **确认优先级**：用户挑选 Phase 1-4 哪个先做
2. **派工**：本报告里的"harness/"和"AGENTS.md"可由 Mavis 立即落地（纯文档）
3. **复核**：1 周后跑 smoke.sh，对比 100 条历史决策的 prompt 改造前/后 A/B
4. **灰度**：Phase 1-2 完成即可小流量上线；Phase 3-4 边跑边迭代

> **报告状态**：✅ 初版完成
> **下一步触发条件**：用户回复"开始 Phase 1"或具体子任务

---

## 12. 决策记录：删除 CLI（2026-07-31）

- **决定**：全砍 `src/advanced_trading_agent/cli/` 整目录 + `src/advanced_trading_agent/interactive_cli.py` + `tests/test_main_cli.py`
- **原因**：Web console (`advanced_trading_agent.web.console`) 已能覆盖所有用户场景；CLI 维护成本（11 个文件、~2500 行、argparse 解析、legacy 兼容）高于价值
- **保留**：
  - `main.py` 瘦身为 re-export 薄壳（88 行），业务函数原样暴露（给测试 + `web/console.py` 内部用）
  - 业务函数迁至 `core/cli_helpers.py`，共享 helper (`setup_logging` / `compact_exception` / `get_llm`) 迁至 `core/_common.py`
  - `config` 从 `main.py` 重新导出（修好了 `tests/test_etf_watchlist.py` 因 `main_mod.config` 缺失而挂的 13 个测试）
- **删除**：
  - `pyproject.toml` 里 `trading-agent = "advanced_trading_agent.main:main"` console script
  - `argparse` 整个 dispatch 树（subcommand + legacy flag 双模式）
  - `interactive_cli.py` 的 Rich REPL
- **迁移**：业务端点（scan / analyze / sector_etf / ask / review / backtest / strategy）由 Layer 1-E 加到 `/api/v1/*`；`web/console.py` 通过 `advanced_trading_agent.main` 调服务层函数，无需再经过 argparse
- **影响范围**：
  - `tests/test_etf_watchlist.py`: 17/20 通过（3 个失败是预先就有的，测的是尚未实现的 `use_autogen` / `allow_roundtable_fallback` / `rules_roundtable_seconds` —— 超出本任务范围）
  - `tests/test_pipeline.py`: 13/13 通过
  - 静态导入 `advanced_trading_agent.main` 和 `advanced_trading_agent.web.console` 全部正常
