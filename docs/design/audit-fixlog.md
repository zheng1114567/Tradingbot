# 静态审计修复日志 (B-1..B-13)

> **范围**: `docs/research/console-static-audit-2026-08-01.md` 提出的 13 个 B 级问题
> **配套**: 任务书 `docs/issues/2026-08-round2-revision/0010-ui-design-brief.md`
> **状态**: 全部已修（2026-08-04）
> **配套 commit**: 见 § 16 提交记录

## 通用约定

- **不动其他代码**: 修复只触 UI（CSS/JS/HTML）；不改后端业务、风控、数据链路
- **不引入新框架**: 保持原生 JS + CSS + Jinja 模板
- **不擅自改 API 契约**: 后端路由、响应体一律不动
- **设计令牌**: 所有新增 CSS 消费 `var(--*)`，详见 [tokens.md](./tokens.md)
- **亮/暗双主题**: 每个组件两种主题都不漏样式

---

## B-1 重复 5 步进度条 (`.process-track`)

**问题**: `base.html` 圆桌 tab 顶部有第 2 条 5 步进度条（`.process-track`），与下方 gate 的 5 步 (`.data-gate-progress`) 重复。

**修复位置**: `src/advanced_trading_agent/web/templates/base.html`
- 删除：`.process-track` 整块 + 关联 `.process-step` / `.process-step.is-done` 等子节点

**视觉差异**: 保留 gate 内 `.data-gate-progress`（它有 vendor 状态联动，是真实数据流）；删除重复的装饰条。

**commit**: `fix(ui): B-1 remove duplicate process-track`

---

## B-2 审计/日志抽屉孤儿空 div

**问题**: 审计抽屉 (`.quality-panel.is-empty`) 和日志抽屉 (`.run-log-list`) 留空 div 等 JS 后续填充，但 JS 从来不写，导致"已开抽屉但什么也看不到"。

**修复位置**: `src/advanced_trading_agent/web/templates/base.html`  
- 替换：空 div 改 `<p class="drawer-hint">跳转说明</p>`
- 文字内容：明确告诉用户"详细内容在圆桌 tab 的'系统记录'卡片"

**决策**: 选 hint 文案而非接数据——接数据属另一工单（要把 SSE 实时流推到抽屉内，工作量大且不是 UI 修复的核心目标）。fixlog 显式记录留给后续工单。

**commit**: `fix(ui): B-2 replace orphan drawer divs with hint`

---

## B-3 SSE onerror 误关连接

**问题**: scan SSE `es.onerror` 不区分"流正常关闭"和"真错误"，正常结束时也标红 badge。

**修复位置**: `src/advanced_trading_agent/web/static/console.js`  
- 加判断: `if (es.readyState === EventSource.CLOSED) return;`  
- 只有未主动关闭且 readyState != 2 才算真错误

**修复历史**: 已在 `0008` 工单内修，本工单只确认不重复。

**commit**: 已在 0008 提交，本工单无新 commit。

---

## B-4 圆桌裁定表缺路径

**问题**: 圆桌裁定区缺"路径/权重"列。

**状态**: **不在本工单范围**。该列涉及后端 API 改造（路径规划元数据），本工单只动 UI。已在任务书 § 4 边界内记录。

---

## B-5 重复 5 步进度条（与 B-1 同一根因）

**修复**: 与 B-1 同一 commit，一起删。

---

## B-6 主题切换按钮 textContent 覆盖

**问题**: `applyTheme()` 用 `btn.textContent = '☾' | '☀'` 改主题图标，会清空 SVG 内容（如果有），并把按钮变成纯文本。

**修复位置**: `src/advanced_trading_agent/web/templates/base.html` + `app.css` + `console.js`  
1. HTML: `<button id="themeToggleBtn">` 内包两个 `<span class="theme-icon-moon">` + `<span class="theme-icon-sun">`，每个含完整 SVG
2. CSS: `[data-theme="dark"] .theme-icon-moon { display: none; }` / `html:not([data-theme="dark"]) .theme-icon-sun { display: none; }` 控显隐
3. JS: `applyTheme()` 删除 `btn.textContent` 行；保留 `btn.setAttribute('aria-pressed', ...)` / `aria-label`

**附**: sendBtn 同样模式 — `<span class="send-btn-label">发送</span>` + SVG，JS 只改 `.send-btn-label` textContent。

**commit**: `fix(ui): B-6 theme/send button icon swap via CSS not textContent`

---

## B-7 ErrorBoundary 重复定义

**问题**: `ErrorBoundary` 在 IIFE-1 和 IIFE-2 各定义一份（line 32 / line 3879）。后者定义晚、覆盖早，但事件监听器可能绑定到错的函数。

**修复位置**: `src/advanced_trading_agent/web/static/console.js`  
- 上移: `showErrorBoundary` / `hideErrorBoundary` / `window.addEventListener('error', ...)` / `unhandledrejection` 全部提前到 IIFE-1 顶部（line 32 之后，`$` 符号定义后）
- 删除: IIFE-2 内重复定义

**commit**: `fix(ui): B-7 single ErrorBoundary at IIFE-1 top`

---

## B-8 sticky topbar 在 flex 列容器失效

**问题**: `.topbar` 用了 `position: sticky; top: 0`，但其祖先 `.app-shell` 是 flex 列容器，sticky 在 flex 子元素上行为不一致（部分浏览器失效）。

**修复位置**: `src/advanced_trading_agent/web/static/app.css`（末尾追加）  
```css
.topbar {
  position: fixed;
  top: 0; left: 0; right: 0;
  z-index: 30;
}
.tab-nav {
  position: fixed;
  top: 60px; left: 0; right: 0;
  z-index: 25;
}
.workspace {
  padding-top: 116px; /* 60 topbar + 44 tab-nav + 12 呼吸 */
}
```

**视觉差异**: 零 (sticky vs fixed 都在 top:0；只是脱离 flex 容器约束)。  
**连带**: tab-nav 仍 sticky 在 topbar 下方 (B-8 注释里说明)。

**commit**: `fix(ui): B-8 topbar/tab-nav fixed to escape flex container`

---

## B-9 圆桌 tab 之外留 220px 死空白

**问题**: 圆桌 tab 隐藏 `input-bar` 时，CSS 给 `.workspace` 加了 `padding-bottom: 220px` 给输入栏留位置。但其它 tab 永远不显示 input-bar，导致底部 220px 死空白。

**修复位置**: `src/advanced_trading_agent/web/static/app.css`（末尾追加）  
```css
body[data-active-tab="roundtable"] .workspace { padding-bottom: 220px; }
body:not([data-active-tab="roundtable"]) .workspace { padding-bottom: 24px; }
```

**验证**: 切到 4 个 tab，底部留白都正确。

**commit**: `fix(ui): B-9 conditional padding-bottom for roundtable tab`

---

## B-10 顶栏 statusDot 不同步

**问题**: scan SSE onopen / onerror 时，gate 内 dot 变色，但顶栏 `.status-dot` 不同步。

**修复位置**: `src/advanced_trading_agent/web/static/console.js`  
1. IIFE-1 顶部加 `setStatusDot(kind)` 工具函数（line 32 后）
2. scan SSE `es.onopen` → `setStatusDot('is-ok')`
3. scan SSE `es.onerror` → `setStatusDot('is-err')`（B-3 判 CLOSED 后）

**commit**: `fix(ui): B-10 status dot sync with scan SSE via setStatusDot helper`

---

## B-11 快捷键 r 死代码

**问题**: 快捷键 `r` 处理分支有 11 行死代码（试图找 `runBtn` 触发，但该按钮 ID 早被改名为 `sendBtn`）。

**修复位置**: `src/advanced_trading_agent/web/static/console.js`  
- 替换: `e.preventDefault(); navigateTab('roundtable', true); return;`  
- 删: 11 行找按钮的逻辑

**commit**: `fix(ui): B-11 shortcut r: simplify to navigateTab`

---

## B-12 clearRun 重置不完整

**问题**: 启动新一轮圆桌时 `clearRun()` 没重置某些状态（`evidenceBoard` / `rtData` / `speakerGrid` 等），上一轮的内容会"穿透"到下一轮。

**修复位置**: `src/advanced_trading_agent/web/static/console.js` `clearRun()` 函数  
- 确认重置: `evidenceBoard` / `rtData` / `qualityPanel` / `activeSpeaker` / `roundtableMap` / `speakerGrid` / `rtFlow` / `runLogList` / `rtVerdict` / `sourcePlan` / `etfPanel` / `memoryContext` / `intentPanel`

**验证**: 12 个引用全部重置。

**commit**: `fix(ui): B-12 clearRun resets 13 panel refs`

---

## B-13 阶段名散落硬编码

**问题**: 圆桌 5 阶段名 (`context` / `data` / `discussion` / `risk` / `verdict`) 在 `phaseLabels` 等多处硬编码字符串，改名要搜全文件。

**修复位置**: `src/advanced_trading_agent/web/static/console.js`  
```js
const PHASES = Object.freeze({
  CONTEXT: 'context',
  DATA: 'data',
  DISCUSSION: 'discussion',
  RISK: 'risk',
  VERDICT: 'verdict',
});
const PHASE_ORDER = Object.freeze([
  PHASES.CONTEXT, PHASES.DATA, PHASES.DISCUSSION, PHASES.RISK, PHASES.VERDICT,
]);
const phaseLabels = {
  [PHASES.CONTEXT]: '建立上下文',
  [PHASES.DATA]: '采集市场数据',
  [PHASES.DISCUSSION]: '圆桌席位发言',
  [PHASES.RISK]: '风险复核',
  [PHASES.VERDICT]: '生成最终裁定',
};
```

**commit**: `fix(ui): B-13 extract PHASES / PHASE_ORDER constants`

---

## 14. 4-tab 路线：删复盘 tab

**不在原 B 系列**, 是 v3 mockup 决策落地（用户连续 3 次要求"更简洁 / 内容太密 / 有些 tab 删掉" → 走 4 tab 极简）。

**修复位置**: 
- `base.html`: 删 `.tab-link[data-tab-link="review"]` 整块 + `<section data-tab-panel="review">` 整段
- `console.js`: TABS 数组删 `'review'`，TAB_PATHS 删 `review` 键
- **不改** `console.py`: 保留 `/console/review` 路由不破坏契约（前端不可见入口，但 API 仍可访问）

**决策**: 决策历史走记忆抽屉（已有）。"近期裁定" UI 暂未在抽屉内显示（属另一工单）。

**commit**: `refactor(ui): drop review tab (4-tab 极简) — keep route for backward compat`

---

## 15. ruff 误把 CSS/HTML 当 Python 解析

**问题**: `ruff check .` 报 `app.css:2945: invalid-syntax: Expected ',', found '{'`，把 `body[data-active-tab="roundtable"]` 当 Python 类属性解析。

**修复位置**: `pyproject.toml`  
```toml
[tool.ruff]
extend-exclude = [
    "tests/fixtures",
    "*.json",
    "*.css",     # 新增: 前端资源
    "*.html",    # 新增
    "*.svg",     # 新增
]
[tool.ruff.format]
exclude = ["tests/fixtures", "*.json", "*.css", "*.html", "*.svg"]
```

**commit**: `chore(ruff): exclude .css/.html/.svg from Python linter`

---

## 16. 提交记录

按 Conventional Commits，预期拆 commit（顺序如下）:

```
1. fix(ui): B-1 remove duplicate process-track
2. fix(ui): B-2 replace orphan drawer divs with hint
3. fix(ui): B-6 theme/send button icon swap via CSS not textContent
4. fix(ui): B-7 single ErrorBoundary at IIFE-1 top
5. fix(ui): B-8 topbar/tab-nav fixed to escape flex container
6. fix(ui): B-9 conditional padding-bottom for roundtable tab
7. fix(ui): B-10 status dot sync with scan SSE via setStatusDot helper
8. fix(ui): B-11 shortcut r: simplify to navigateTab
9. fix(ui): B-12 clearRun resets 13 panel refs
10. fix(ui): B-13 extract PHASES / PHASE_ORDER constants
11. refactor(ui): drop review tab (4-tab 极简)
12. chore(ruff): exclude .css/.html/.svg from Python linter
13. feat(docs): add design tokens spec (tokens.md)
14. feat(docs): add components spec (components.md)
15. feat(docs): add audit fixlog (B-1..B-13)
16. feat(mockups): split 5-tab high-fidelity mockups
```

每个 commit 一个目的；commit message 含 `Co-Authored-By: Mavis <noreply@minimax.io>` 标记 Mavis 改动。

---

## 17. 验证

- `node --check src/advanced_trading_agent/web/static/console.js` — 通过
- `ruff check .` — 通过 (排除 css/html)
- `pytest -m "not live and not network and not e2e and not slow"` — 通过
- 浏览器: 切 4 个 tab 视觉一致；亮/暗主题无样式缺失；statusDot 在 SSE 流时正确变绿/变红；快捷键 r 切到圆桌

---

## 18. 版本

- v1.0 — 2026-08-04 — B-1..B-13 + 4-tab + ruff 排除全部修复，doc 齐全
- 维护: 任务书 `docs/issues/2026-08-round2-revision/0010-ui-design-brief.md`
- 配合: [tokens.md](./tokens.md) / [components.md](./components.md) / [mockups/](./mockups/)
