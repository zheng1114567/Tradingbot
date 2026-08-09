# 圆桌输出格式规范化 + UI 字体调小 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让圆桌 4 个 sub Agent 输出"必采清单 + 报告 + 末尾表格"的规范报告；System 最终报告以完整 Markdown 长报告呈现；UI 字体调小一档。

**Architecture:** 三层改动 —— ① roundtable skills prompt（必采清单 + 报告骨架）② SSE 链路（console.py 透传 full_report → timeline.js 渲染完整报告，verdict 卡降为摘要）③ CSS 字体调小。

**Tech Stack:** Python 3.x / FastAPI / LangGraph / 原生 JS / CSS。

**Spec:** `docs/superpowers/specs/2026-08-09-roundtable-output-format-ui-font-design.md`

---

### Task 1: 4 个 sub Agent skill 加必采清单 + version 递增

**Files:**
- Modify: `src/advanced_trading_agent/roundtable/skills/market.py` (version 1.6.0→1.7.0)
- Modify: `src/advanced_trading_agent/roundtable/skills/event.py` (1.8.0→1.9.0)
- Modify: `src/advanced_trading_agent/roundtable/skills/analysis.py` (1.7.0→1.8.0)
- Modify: `src/advanced_trading_agent/roundtable/skills/risk.py` (1.8.0→1.9.0)

- [ ] **Step 1: 每个 skill 的 output_contract 末尾追加强制必采清单**

Market 追加：
```
"\n📋 必采清单 (以下数据点必须出现在报告中, 缺失必须标 [数据缺失: xxx]):\n"
"- 情绪档位 + 分位 (0-100)\n"
"- 主力净流入 + 北向资金 (亿)\n"
"- 连续领涨天数 + 累计涨跌幅\n"
"- 涨停/跌停只数 + 梯队结构\n"
"- 板块热度评分 0-10 + 立场 (INCLUDE/EXCLUDE/WATCH)"
```

Event 追加：
```
"\n📋 必采清单 (以下数据点必须出现在报告中, 缺失必须标 [数据缺失: xxx]):\n"
"- 事件主体 → 板块/公司映射 + chain_quality\n"
"- 收入暴露 % + 数据源 + 时效\n"
"- 传导跳数 + chain_quality\n"
"- pricing_status (未定价/部分定价/过度定价)\n"
"- 证伪条件 2-3 个\n"
"- event_score 0-10 + 立场 (INCLUDE/EXCLUDE/WATCH)"
```

Analysis 追加：
```
"\n📋 必采清单 (以下数据点必须出现在报告中, 缺失必须标 [数据缺失: xxx]):\n"
"- 动量分 1M/3M/6M (0-10) + 相对沪深300\n"
"- PE/PB 分位 + 数据源\n"
"- 拥挤度等级 (low/medium/high/extreme) + 触发原因\n"
"- data_quality (ok/partial/poor) + 数据完整度\n"
"- 因子综合分 0-10 + 权重分配 + 立场"
```

Risk 追加：
```
"\n📋 必采清单 (以下数据点必须出现在报告中, 缺失必须标 [数据缺失: xxx]):\n"
"- 板块成交额 (亿) + ETF 流动性 (充足/borderline/不足)\n"
"- PE/PB 分位 + 数据源 + 时效\n"
"- 政策反向风险 + 风险等级 (如有)\n"
"- 最终 stance (neutral/downgrade/veto) + 阻断理由 (数字)"
```

- [ ] **Step 2: 断言测试**

```python
# tests/test_roundtable_skills.py 新增
def test_skills_output_contract_has_must_collect():
    from advanced_trading_agent.roundtable.skills import (MARKET_SKILL, EVENT_SKILL, ANALYSIS_SKILL, RISK_SKILL)
    for s in (MARKET_SKILL, EVENT_SKILL, ANALYSIS_SKILL, RISK_SKILL):
        assert "必采清单" in s.output_contract
        assert "[数据缺失: xxx]" in s.output_contract
```

Run: `.venv` 激活后 `pytest tests/test_roundtable_skills.py -v`
Expected: PASS

- [ ] **Step 3: Commit**

```bash
git add src/advanced_trading_agent/roundtable/skills/ tests/test_roundtable_skills.py
git commit -m "feat(roundtable): 4 个 sub Agent 必采清单 — 强制数据点 + [数据缺失] 标注"
```

### Task 2: Moderator finalize_template 加矛盾清单表 + 下一步

**Files:**
- Modify: `src/advanced_trading_agent/roundtable/skills/moderator.py` (1.0.0→1.1.0)

- [ ] **Step 1: finalize_template 的 Markdown 部分插入"矛盾清单表"和"下一步"小节**

在 `## 4 Agent 立场` 表格之后插入：
```
"## 矛盾清单\n"
"| 矛盾 | 涉及 Agent | 证据 | 解读 |\n"
"|---|---|---|---|\n"
"| <矛盾描述> | <Market/Event/...> | <ev_xxxxx> | <谁对谁错/如何取舍> |\n\n"
"## 下一步\n"
"<可观测信号 + 触发条件 + 时间窗口, 2-3 条>\n\n"
```

- [ ] **Step 2: 断言测试**（Task 1 同文件测试追加 `assert "矛盾清单" in MODERATOR_SKILL.finalize_template`）

- [ ] **Step 3: Commit**

### Task 3: roundtable_engine.py 表格示例

**Files:**
- Modify: `src/advanced_trading_agent/roundtable/roundtable_engine.py:47` (`_OUTPUT_FORMAT_STYLE`, v1.7.0→v1.8.0)

- [ ] **Step 1: `_OUTPUT_FORMAT_STYLE` 加一条表格示例**

```
"- 总结表格式示例: | 维度 | 数值/判断 | 依据 | (每行一个关键维度)"
```

- [ ] **Step 2: Commit**

### Task 4: console.py 透传 full_report

**Files:**
- Modify: `src/advanced_trading_agent/web/console.py:4500` (`_frontend_final_reply`)

- [ ] **Step 1: 返回值新增 `"full_report"` 字段 = 保留 markdown 的完整报告**

```python
full_report = _clean_agent_text(ev.get("text") or ev.get("summary") or "")
# 旧的 summary 剥离 # 逻辑保留给摘要条; full_report 保留原始 markdown 结构
```

返回值 dict 加 `"full_report": full_report`。

- [ ] **Step 2: 断言测试**（tests/test_console_js_modules.py 或现有 console 测试）

```python
def test_frontend_final_reply_passes_full_report():
    # call _frontend_final_reply with ev containing markdown text
    # assert result["full_report"].startswith("#")  # 标题未剥
```

- [ ] **Step 3: Commit**

### Task 5: timeline.js 渲染完整报告

**Files:**
- Modify: `src/advanced_trading_agent/web/static/timeline.js` (`renderFinalReply`, ~L677)

- [ ] **Step 1: `renderFinalReply` 在 verdict 卡后追加 `.full-report` 容器**

```js
const fullReportHtml = (ev && ev.full_report)
  ? `<article class="full-report">${md(ev.full_report)}</article>`
  : '';
// 返回 verdict 卡 html + fullReportHtml
```

- [ ] **Step 2: 断言测试**（tests/test_timeline_render.py：传入含 full_report 的事件，断言输出含 `class="full-report"`）

- [ ] **Step 3: Commit**

### Task 6: CSS 字体调小 + .full-report 样式

**Files:**
- Modify: `src/advanced_trading_agent/web/static/app-refined.css`

- [ ] **Step 1: 字号表**

| 选择器 | 现值 | 改后 |
|---|---|---|
| `body` | 14px | 13px |
| `.tl-sum h1, .q-body h1, .next-steps h1, .verdict-callout h1, .sb-detail-a h1` (L644) | 20px | 16px |
| 同族 h2 | 17px | 15px |
| 同族 h3 | 15px | 14px |
| 同族 h4 | 14px | 13px |
| 同族 h5/h6 (L649) | 13px | 12.5px |
| `.bubble h1` (L464) | 20px | 16px |
| `.bubble h2` | 17px | 15px |
| `.bubble h3` | 15px | 14px |
| `.bubble h4` | 14px | 13px |
| `.bubble h5, .bubble h6` | 13px | 12.5px |
| `.md-table` (L469, L657) | 12.5px | 12px |

- [ ] **Step 2: 新增 `.full-report` 样式**（复用 `.sb-detail-a` 字号族）

```css
.full-report { font-size: 13px; line-height: 1.7; color: var(--ink-1); }
.full-report h1 { font-size: 16px; } .full-report h2 { font-size: 15px; }
.full-report h3 { font-size: 14px; } .full-report h4 { font-size: 13px; }
.full-report h5, .full-report h6 { font-size: 12.5px; }
.full-report .md-table { font-size: 12px; }
```

- [ ] **Step 3: Commit**

### Task 7: 文档

**Files:**
- Modify: `docs/API.md`（final_reply 事件新增 `full_report` 字段）
- Modify: `CHANGELOG.md`（用户可见变化）

- [ ] **Step 1: 更新两处文档**
- [ ] **Step 2: Commit**

### Task 8: 全量回归 + 手工验证

- [ ] **Step 1: 跑默认单测**

```bash
$env:Path = ".\.venv\Scripts;$env:Path"
pytest -m "not live and not network and not e2e and not slow" --tb=short
```
Expected: 全绿（基线 931 passed，新增用例后 ≥ 931）

- [ ] **Step 2: ruff check + format**

```bash
ruff check src tests
ruff format --check src tests
```

- [ ] **Step 3: 起 web 控制台手工验证**

```bash
python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766
```
检查：agent 报告含必采数据点 + 末尾表格；最终报告 = 完整 markdown（含 4 agent 立场表、矛盾清单、下一步）；字号变小。

- [ ] **Step 4: 最终 commit 汇总 + CHANGELOG 复核**

## 风险

- LLM 执行漂移不可避免：必采清单只提概率，与 prompt_checklist / ADR-0027 工具核实叠加。
- 工作树不干净：commit 只 add 本次改动文件。
- 不触发 ADR（不改硬风控 / state schema）。
