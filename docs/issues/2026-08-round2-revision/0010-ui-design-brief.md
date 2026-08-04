# [0010] UI 设计任务书 — 全套 UI 体系

- **Type**: design + implementation brief (派发给 UI agent)
- **Date**: 2026-08-04
- **Parent**: `docs/issues/0008-code-review-and-fix-plan.md`（UI 相关修复）+ `docs/research/console-static-audit-2026-08-01.md`（B-1..B-13）
- **执行人**: 由维护人派发的独立 UI agent（本文件即任务书）
- **工作目录**: 仓库根 `C:\Users\Administrator\Desktop\trading agent\advanced_trading_agent`

---

## 任务

在**现有 UI 基础之上**交付一套完整的 UI 设计体系：收口设计令牌 → 组件库规范 → 5-tab 交互统一 → 修复静态审计 B-1..B-13 → 产出高保真原型与实现。**不做从零重写**：当前已有 5-tab 布局、67 个 CSS 变量（亮/暗双主题）、4 个抽屉、2933 行 app.css。

## 必读（按顺序）

1. `harness/AGENT_CONTEXT.md`（5 分钟快照，§4 前端入口、§8 派任务规范）
2. `src/advanced_trading_agent/web/templates/base.html`（结构：5-tab nav + 4 抽屉 + 面板）
3. `src/advanced_trading_agent/web/static/app.css`（**2933 行**，`--*` 设计令牌在顶部，共 67 个）
4. `src/advanced_trading_agent/web/static/console.js`（**3386 行**，单页 SPA，无框架无构建）
5. `docs/research/console-static-audit-2026-08-01.md`（**B-1..B-13** 待修清单，逐条有触发/证据/修法建议）
6. `docs/issues/2026-08-round2-revision/0008-code-review-and-fix-plan.md`（A13 前端 gate 已修项，避免重复）
7. `AGENTS.md` §3/§6（规约：不改硬风控、Conventional Commits、中文为主）

## 现状快照（已核实）

| 项 | 现状 |
|----|------|
| 布局 | `data-active-tab` + `data-active-page` 双状态；5 tab：圆桌/账户/风控/数据/复盘 |
| 主题 | `:root` 亮色 + `[data-theme="dark"]` 暗色（app.css:58 起），67 个 `--*` 变量 |
| 语义色 | brand(陶土橙 #c75f3c)/green/amber/red/blue/violet + soft 变体 |
| 组件 | hero 卡片、gate 卡片（hero+vendor 表+stats+进度条）、徽章、抽屉、toast、banner、5 步进度条 |
| 抽屉 | audit（数据源审计）/ memory（记忆）/ logs（日志）/ settings（LLM 设置）|
| 已知坏点 | B-1..B-13（详见审计文档）|

## 要做的事（交付物）

### 1. 设计令牌收口（Design Tokens）
- 审查现有 67 变量：补缺失语义（间距/字阶/层级/聚焦态/z-index/动效时长），形成**语义化命名表**
- 产出 `docs/design/tokens.md`：每个令牌的名称 / 值 / 用途 / 亮暗值对照
- 目标：新组件只消费令牌，不出现硬编码色值/间距（grep 检查 `app.css` 中非 `--*` 的字面量）

### 2. 组件库规范
- 从现有实现提炼组件清单：卡片 / 按钮 / 徽章 / 进度步进 / 进度条 / 抽屉 / toast / banner / 空态 / 加载态 / 错误态 / 表格 / 输入框
- 产出 `docs/design/components.md`：每个组件的 class 命名、状态（default/hover/focus/disabled）、何时用
- 收敛重复样式（B-1 的死进度条、B-9 的 220px 死空白等顺带清理）

### 3. 5-tab 交互统一
- 各 tab 的导航 / 加载 / 空态 / 错误态 / 刷新行为一致（账户/风控/数据/复盘 tab 与圆桌对齐）
- `data-active-page` 与 `data-active-tab` 状态机合并（**B-4**），旧 API 残活清理

### 4. 修复静态审计 B-1..B-13
逐条处理，产出 `docs/design/audit-fixlog.md` 记录每项结论（已修/需后端配合/暂缓+理由）：
- **纯 CSS/JS 可直接修**：B-1 死进度条、B-2 抽屉孤儿 ID、B-5 阶段命名、B-6 sendBtn SVG、B-8 sticky topbar、B-9 死空白、B-10 状态点、B-11 快捷键死代码、B-13 phase 解耦
- **需后端配合（标注，不在本任务擅自改 API）**：B-7 ErrorBoundary 覆盖范围、B-12 evidenceBoard innerHTML（如与后端数据格式相关）
- B-3 SSE onerror 已在 0008 修复，**勿重复**，只需验证

### 5. 关键视图高保真
- 产出**可运行的 HTML/CSS 原型页**（`docs/design/mockups/`，纯静态，引用现有令牌）：
  1. 圆桌 tab（含 gate 卡片 ready/not_ready/degraded 三态 + 非交易日 banner + SSE 进度）
  2. 数据 tab（gate + vendor 表 + 扫描进度）
  3. 风控 tab（风险快照）
  4. 复盘 tab（记忆/对话列表）
  5. 账户 tab
- 每个原型标注与现有 DOM 的映射（哪个 id/class 对应），便于后续直接落地

### 6. 可访问性与一致性
- focus 可见、`aria-*` 补全、对比度达标（WCAG AA，重点 check amber/red 在小字号）
- 亮/暗主题下所有状态样式齐全

### 7. K线图可视化（2026-08-04 新增）
后端 `data_agent/kline_analysis.py` 已产出 OHLC + MACD/KDJ/RSI/BOLL + 蜡烛图形态列，
本任务把 **K 线蜡烛图**画到 web console：
- **位置**：圆桌 tab 分析详情 / 数据 tab，对所选 ticker 或推荐 ETF 展示日 K 蜡烛图
- **数据源**：后端已有日线 OHLC（`data/health` 或新增轻量端点返回最近 N 根 K 线 +
  指标列）；本任务**不新增后端逻辑**，只消费现有字段
- **图表元素**：
  - 蜡烛图（红涨绿跌 A 股配色，或绿涨红跌按主题）、MA5/10/20 均线叠加
  - 下方副图：MACD（或 KDJ/RSI，可切换）柱状 + 线
  - 最近 K 线的形态标注（如"锤子线/吞没"，消费 `pattern_*` 列）
  - 缩放/悬浮 tooltip（OHLC + 指标值）
- **实现约束**：无第三方图表库（保持原生 SVG/Canvas），复用现有令牌
- **验收**：能本地打开看到真实 ticker 的日 K；亮暗主题下都清晰；形态标注正确

## 不要做（约束）

- ❌ 不重构 `web/console.py` 后端结构（那是 0009-W5a，另行排期）
- ❌ 不改业务/决策/风控/数据链路逻辑——纯展示层
- ❌ 不引入新框架/构建工具（保持原生 JS + CSS + 模板）
- ❌ 不删除或重命名现有令牌语义（向后兼容；要改须在 tokens.md 记录迁移表）
- ❌ 不擅自改 API 响应契约（后端字段已定；如确实需要，写入"需后端配合"清单）
- ❌ 不重写 B-3（已在 0008 修复）
- ❌ 不在根目录留一次性脚本（产出放 `docs/design/`）

## 验收标准

- [ ] `docs/design/tokens.md` / `components.md` / `audit-fixlog.md` 齐全，令牌表亮暗对照完整
- [ ] `docs/design/mockups/` 5 个原型页可本地打开（file:// 即可），引用现有令牌
- [ ] B-1..B-13 逐条在 fixlog 有结论（已修/后端/暂缓），纯 CSS/JS 项落地到 `app.css`/`console.js`/`base.html`
- [ ] 落地改动：`pytest -m "not live and not network and not e2e and not slow" --tb=short` 全绿（基线 804 passed）
- [ ] `node --check src/advanced_trading_agent/web/static/console.js` 通过；`ruff check .` 通过
- [ ] 新增 CSS 全部消费 `--*` 令牌（grep 验证无字面量色值）
- [ ] 亮/暗主题切换无样式缺失
- [ ] 提交走 Conventional Commits，可拆多个

## 完成后回报（≤15 行）

1. 交付物清单（tokens/components/fixlog/mockups 路径）
2. B-1..B-13 勾选结果表（已修 N / 需后端 M / 暂缓 K）
3. 改动文件列表 + `git show --stat HEAD`
4. 全量测试结果
5. 需维护人决策的点（如有：API 契约变更、设计方向分歧）

## Reference

- `docs/research/console-static-audit-2026-08-01.md`（B 系列全部）
- `docs/issues/2026-08-round2-revision/0008-code-review-and-fix-plan.md`（A13 已修项）
- `AGENTS.md` §4（测试/ruff 命令）/ §6（commit 规范）
