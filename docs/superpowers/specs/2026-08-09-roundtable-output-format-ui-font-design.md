# 圆桌输出格式规范化 + UI 字体调小（设计）

> 日期：2026-08-09 ｜ 状态：待用户 review ｜ 范围：roundtable prompt / SSE 链路 / web UI 字体

## 1. 背景与问题

用户反馈三个问题：

1. **输出乱**：圆桌 Agent（Market/Event/Analysis/Risk）输出格式不统一、自由发挥，
   既不是规范的表格也不是结构化的报告，看起来乱。
2. **信息量太少**：Agent 报告缺少强制数据点，关键维度（资金/估值/流动性等）经常
   漏报或含糊，读者看不懂。
3. **UI 字体太大**：System 最终报告及整个 web UI 字号偏大（markdown 标题 h1=20px，
   body=14px），小屏阅读压力大。

### 根因分析（已侦察确认）

- prompt 已有 `_OUTPUT_FORMAT_STYLE`（v1.7.0）要求"开篇结论 → 语义小节 → 末尾总结表"，
  但**无强制字段清单、无表格示例**，LLM 执行漂移 → 乱 + 信息少。
- Moderator 已生成完整 Markdown 报告（含 4 Agent 立场表），但后端
  `console.py:_frontend_final_reply` 把 `ev["text"]` 的 markdown 标题剥掉压成一行
  summary，前端只渲染 verdict 卡片 —— **完整报告在链路里丢失**。
- CSS 中 `.tl-sum / .bubble / .verdict-callout` 的 h1=20px / h2=17px / h3=15px，
  body=14px。

## 2. 参考学习（GitHub 业界做法）

| 项目 | 做法 | 借鉴点 |
|---|---|---|
| TauricResearch/TradingAgents（96.8k★） | 每 agent prompt 硬性要求"详细报告 + 末尾 Markdown 表格" | 报告 + 末尾表格是标准姿势 |
| simonlin1212/TradingAgents-astock（2.8k★） | prompt 内置「📋 必采清单」：强制数据点必须出现，缺失标 `[数据缺失: xxx]` | **必采清单 = 解决信息量少的杀手锏** |
| HKUDS/Vibe-Trading（30.4k★） | skill 模块化（89 领域 skills + swarm teams） | skill 组织方式（本项目已有 roundtable/skills/，不迁移） |

## 3. 目标与非目标

### 目标

1. 每个 sub Agent 输出**结构固定的报告**：开篇 1 句结论 → 语义小节 → 末尾总结表 → 立场。
2. 每个 sub Agent 有**必采清单**：清单字段必须出现，缺失显式标 `[数据缺失: xxx]`。
3. System 最终报告 = **完整 Markdown 长报告**：裁定 → 四 agent 摘要 → 立场对比表 →
   矛盾 → 下一步；verdict 卡保留为报告上方的摘要条。
4. UI 字体整体调小一档。

### 非目标

- 不做 JSON-only 结构化输出（方案 B 被否，破坏流式体验）。
- 不迁移 Vibe-Trading 的 skill 机制（本项目已用 RoundtableSkill dataclass）。
- 不改 coding team sub-agent（`~/.pi/agent/agents/`），用户确认范围 = 圆桌。

## 4. 设计

### 4.1 Prompt 层：必采清单 + 报告骨架强化

**必采清单**追加到 4 个 skill 的 `output_contract` 末尾（frozen dataclass 字符串拼接，
不加字段，不破坏 schema 断言）：

- `roundtable/skills/market.py`（version 1.6.0 → 1.7.0）
- `roundtable/skills/event.py`（1.8.0 → 1.9.0）
- `roundtable/skills/analysis.py`（1.7.0 → 1.8.0）
- `roundtable/skills/risk.py`（1.8.0 → 1.9.0）

| Agent | 必采数据点（缺失标 `[数据缺失: xxx]`） |
|---|---|
| Market | 情绪档位+分位(0-100) / 主力净流入+北向(亿) / 连续领涨天数+累计涨幅 / 涨停+跌停只数+梯队 / 板块热度评分0-10+立场 |
| Event | 实体映射+chain_quality / 收入暴露%+数据源+时效 / 传导跳数+chain_quality / pricing_status / 证伪条件2-3个 / event_score0-10+立场 |
| Analysis | 动量分1M/3M/6M(0-10)+相对强弱 / PE/PB分位+数据源 / 拥挤度等级+触发原因 / data_quality+完整度 / 因子综合分0-10+权重+立场 |
| Risk | 板块成交额(亿)+ETF流动性(充足/borderline/不足) / PE/PB分位+数据源+时效 / 政策反向风险+等级 / stance(neutral/downgrade/veto)+阻断理由(数字) |

**表格示例**写入 `roundtable_engine.py` 的 `_OUTPUT_FORMAT_STYLE`（v1.7.0 → v1.8.0），
给 LLM 一个标准表格长相：

```markdown
| 维度 | 数值/判断 | 依据 |
|---|---|---|
| 情绪面 | 温热 (分位 72) | 涨停 34 家, 连板高度 5 板 |
| 资金面 | 主力 +2.3 亿, 北向 +5 亿 | 东财 push2delay 2026-08-09 |
```

**Moderator**（`moderator.py` finalize_template）：报告结构明确为
`裁定 → 四 agent 摘要 → 立场对比表 → 矛盾清单 → 下一步`，矛盾从叙述改为
`| 矛盾 | 涉及 Agent | 证据 | 解读 |` 表。

### 4.2 System 报告链路：后端透传完整报告

`web/console.py`：

- `_frontend_final_reply(...)` 新增 `"full_report"` 字段 = `ev["text"]` 清洗后的
  完整 Markdown（保留标题结构，只做 `_clean_agent_text` 的通用清理，**不再剥 `#`**）。
- `summary` 保留（摘要条仍用），但不再以它替代完整报告。
- `_frontend_verdict_card(...)` 不变（摘要卡字段），仅确保 `ev["text"]` 可回传。

`web/static/timeline.js`：

- `renderFinalReply(...)`：若 `ev.full_report` 存在，渲染一份 `<article class="full-report">`
  完整 Markdown（复用 `md()`），置于 verdict 摘要卡之后；无 full_report 时维持旧行为。

`web/static/app-refined.css`：

- 新增 `.full-report` 样式（markdown 排版区，与 `.sb-detail-a` 同族字号规则）。

### 4.3 UI 字体调小

`web/static/app-refined.css`：

| 选择器 | 现值 | 改后 |
|---|---|---|
| `body` | 14px | **13px** |
| `.tl-sum h1 / .bubble h1 / .verdict-callout h1 / .sb-detail-a h1` 等 | 20px | **16px** |
| h2 | 17px | **15px** |
| h3 | 15px | **14px** |
| h4 | 14px | **13px** |
| h5/h6 | 13px | **12.5px** |
| `.md-table` | 12.5px | **12px** |

原则：markdown 标题字号 = 14px(body) 之上 3/2/1px 阶梯；`line-height` 保持 1.6。
只改字号，不改布局/间距。

## 5. 文件清单

| 文件 | 改动 |
|---|---|
| `src/advanced_trading_agent/roundtable/skills/market.py` | output_contract 加必采清单, version+0.1 |
| `src/advanced_trading_agent/roundtable/skills/event.py` | 同上 |
| `src/advanced_trading_agent/roundtable/skills/analysis.py` | 同上 |
| `src/advanced_trading_agent/roundtable/skills/risk.py` | 同上 |
| `src/advanced_trading_agent/roundtable/skills/moderator.py` | finalize_template 加矛盾清单表 + 下一步, version+0.1 |
| `src/advanced_trading_agent/roundtable/roundtable_engine.py` | `_OUTPUT_FORMAT_STYLE` v1.8.0 + 表格示例 |
| `src/advanced_trading_agent/web/console.py` | `_frontend_final_reply` 透传 `full_report` |
| `src/advanced_trading_agent/web/static/timeline.js` | `renderFinalReply` 渲染 full_report |
| `src/advanced_trading_agent/web/static/app-refined.css` | 字体调小 + `.full-report` 样式 |
| `docs/API.md` | final_reply 新字段 `full_report` |
| `CHANGELOG.md` | 用户可见变化 |

## 6. 测试计划

- `tests/test_roundtable_skills.py`：断言 4 个 skill 的 output_contract 含必采清单
  关键词（如 `[数据缺失`）、version 递增。
- `tests/test_console_js_modules.py` / `tests/test_timeline_render.py`：断言
  `_frontend_final_reply` 含 `full_report` 且保留 `#` 标题；`renderFinalReply`
  对 full_report 渲染 `.full-report` 容器。
- `tests/test_web_ui_role_cards.py`：不回归（若涉及字体/卡片）。
- 回归：`pytest -m "not live and not network and not e2e and not slow" --tb=short`
  （venv，Windows 先 `$env:Path = ".\.venv\Scripts;$env:Path"`）。
- 手工验证：起 web 控制台（端口 8766），跑一轮圆桌，确认：
  agent 报告有末尾表格 + 必采数据点；最终报告是完整 markdown（含 4 agent 立场表、
  矛盾表、下一步）；字号变小。

## 7. 风险与注意事项

1. **LLM 执行漂移不可避免**：必采清单只提高执行概率，不能 100% 保证；
   与现有 prompt_checklist / ADR-0027 工具核实机制叠加使用。
2. **full_report 透传体积**：Moderator 完整报告可能较长，SSE 单事件变大，
   需确认前端渲染无卡顿（md() 已节流渲染）。
3. **version 字段规约**：AGENTS.md §3.3 要求破坏性 +1.0、向后兼容 +0.1；
   必采清单是向后兼容增强 → +0.1，符合 `tests/test_specs_v2.py` 断言。
4. **工作树不干净**：当前 main 分支有大量未提交改动（UI/roundtable 相关），
   本次 commit 只 add 本次改动的文件，不混入其他未提交变更。
5. **不触发 ADR**：改动不涉及硬风控 `hard_risk.py`、不改 state schema
   （`agent_evidence`/`agent_tool_calls`），属 prompt/UI 层 → 无需 ADR，
   但 CHANGELOG + API 文档必须更新（AGENTS.md §5）。
