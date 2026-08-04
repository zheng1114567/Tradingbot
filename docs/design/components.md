# 组件库规范（Components Spec）

> **来源**: `src/advanced_trading_agent/web/static/app.css` 中已实现的 class
> **配套**: [tokens.md](./tokens.md)（所有组件必须消费 `var(--*)`）
> **约定**: BEM 风格但简化 — 一个组件 = 一个 root class + 修饰 class（`is-*` 状态 / `data-state` 切换）
> **版本**: v1.0（2026-08-04 配套 v3.1 UI）

---

## 1. 速查表

| 组件 | Root class | 出现 tab | 状态属性 |
|------|-----------|---------|---------|
| [Hero / 路线判定](#1-hero) | `.route-bar` + `.route-summary` | 圆桌 | — |
| [Gate Card / 数据准备](#2-gate-card) | `.data-gate` | 圆桌 | `data-state="checking\|fetching\|ready\|degraded\|not_ready"` |
| [KPI 网格](#3-kpi) | `.kpi` + `.kpi-grid` | 圆桌（证据看板） | `.is-ok/.is-warn/.is-err/.is-plan/.is-missing` |
| [Phase Track / 阶段进度](#4-phase-track) | `.data-gate-progress` + `.data-gate-step` | 圆桌（gate 内） | `.is-done/.is-active/.is-pending` |
| [Chip / 标签](#5-chip) | `.chip` | 全局 | `.is-free` |
| [Drawer / 抽屉](#6-drawer) | `.drawer` + `[data-drawer]` | 全局 | `aria-hidden` |
| [Toast / Banner](#7-toast-banner) | `.data-gate-session-banner` `.error-boundary` | 全局 | `.is-error/.is-warn/.is-info` |
| [Button / 按钮](#8-button) | `.primary-btn` `.ghost-btn` `.icon-btn` | 全局 | `:disabled` `:hover` |
| [Table / 表格](#9-table) | `.account-table` | 数据 / 账户 / 风控 | 行 `.is-up/.is-down` |
| [Speaker Card / 圆桌席位](#10-speaker-card) | `.speaker-card` | 圆桌 | `.is-speaking/.is-rebutting` |
| [Risk Meter / 风控仪表](#11-risk-meter) | `.risk-meter` `.risk-bar` | 圆桌（侧栏） | `.is-ok/.is-warn/.is-err` |
| [Evidence Stream / 证据流](#12-evidence-stream) | `.evidence-board` + `.evidence-item` | 圆桌 | `.is-ok/.is-warn/.is-err/.is-plan/.is-missing` |
| [Stance Chip / 立场标签](#13-stance-chip) | `.stance-chip` | 圆桌 | `.is-bullish/.is-bearish/.is-neutral` |
| [Confirm Dialog](#14-confirm-dialog) | `.confirm-overlay` | 全局 | — |
| [Onboarding / 新手引导](#15-onboarding) | `.onboarding-modal` | 全局（首次） | `.is-active` |
| [Status Dot / 状态点](#16-status-dot) | `.status-dot` | 顶栏 | `.is-ok/.is-err/.is-warn/.is-pending` |

---

## 1. Hero（路线判定卡）

**位置**: 圆桌 tab 顶部，gate 之下  
**结构**:
```html
<section class="route-bar">
  <div class="route-summary">
    <div class="route-icon"><!-- svg 20x20 --></div>
    <div class="route-info">
      <span class="eyebrow">圆桌</span>
      <strong>ETF 板块扫描 · 8 个候选</strong>
      <small>...</small>
    </div>
    <div class="route-actions"><!-- 按钮组 --></div>
  </div>
</section>
```

**视觉**: 卡片底 `var(--bg-1)`，图标圆角背景 `var(--bg-2)`，分隔线 `var(--line-soft)`。  
**字号**: 标题 16-18px strong，副文 12px ink-2。  
**状态**: 不设 state；改内容时只换 innerText，不换 class。

---

## 2. Gate Card（数据准备卡）

**位置**: 圆桌 tab 顶部（hero 之上）  
**状态机** (5 态 — `data-state`):

| state | 图标色 | hero 边框 | hero 背景 | 语义 |
|-------|--------|-----------|-----------|------|
| `checking` | ink-2 | line-soft | bg-1 | 初次加载 |
| `fetching` | blue | blue 30% | blue-soft | SSE 采集中 |
| `ready` | green | green 30% | green-soft | 数据就绪 |
| `degraded` | amber | amber 30% | amber-soft | 部分失败，仍可用 |
| `not_ready` | red | red 30% | red-soft | 完全失败 / 无缓存 |

**子组件**:
- `.data-gate-head`: 标题 + dot
- `.data-gate-hero`: 大图标 + 主信息 + 右上统计
- `.data-gate-vendors` + `.data-gate-vendor`: 4 供应商 (akshare/eastmoney/mootdx/local_cache)，状态 `.is-ok/.is-fail/.is-empty/.is-pending/.is-retry`
- `.data-gate-progress` + `.data-gate-step`: 5 步进度条 (启动/扫描/共享/逐票/完成)
- `.data-gate-stats`: ready 态显示 (交易日/Top 板块/ETF 池/耗时)
- `.data-gate-actions`: 交易日 input + Top N input + 3 按钮 (采集/重试/重新采集)

**JS 状态切换**: `setDataGateState(state)` 改 `dataset.state`；CSS 自动响应。

---

## 3. KPI 网格

**位置**: 圆桌 tab 证据看板区  
**结构**:
```html
<div class="kpi-grid">
  <article class="kpi is-ok">
    <span class="kpi-dot"></span>
    <span class="kpi-icon">●</span>
    <span class="kpi-label">板块覆盖</span>
    <strong class="kpi-value">8/10</strong>
    <small class="kpi-meta">5 通道</small>
  </article>
  ...
</div>
```

**状态** (5 态, 改 dot + value 颜色):

| 状态 | dot | value | 用 |
|------|-----|-------|----|
| `.is-ok` | green | green | 命中 / 通过 |
| `.is-warn` | amber | amber | 边缘 / 降级 |
| `.is-err` | red | red | 失败 / 阻断 |
| `.is-plan` | brand | brand (虚线边框) | 计划中 |
| `.is-missing` | ink-3 | ink-3 | 数据缺失 |

**布局**: 默认 `repeat(auto-fit, minmax(160px, 1fr))`；hover 边框 `var(--line-strong)`。

---

## 4. Phase Track（5 步进度）

**位置**: gate card 内部  
**结构**:
```html
<div class="data-gate-progress">
  <div class="data-gate-step is-done"><span>01</span><strong>启动</strong><small>解析交易日</small></div>
  <div class="data-gate-step is-active"><span>02</span><strong>扫描</strong><small>5 通道</small></div>
  ...
</div>
```

**连接线**: `.data-gate-progress::before` 横线 + 5 个 dot，纵向 `var(--line-soft)`。
**状态**: `.is-done` (绿) / `.is-active` (brand glow + pulse) / `.is-pending` (ink-3) / `.is-error` (红)。

---

## 5. Chip（标签 / 快捷任务）

**位置**: 输入栏 cost-guard 区（4 个快速提问）  
**结构**:
```html
<button class="chip" data-quick="preview" type="button">
  <span class="chip-name">热门 ETF</span>
  <span class="chip-cost">¥0.5</span>
</button>
```

**状态**: `.is-free` (chip-cost 绿色，免费任务)
**交互**: hover bg-3；click 填入 textarea + 触发 preview/run。

---

## 6. Drawer（抽屉）

**位置**: 全局 4 个抽屉 (memory / audit / logs / settings)  
**结构**:
```html
<aside class="drawer" data-drawer="memory" aria-hidden="true">
  <div class="drawer-backdrop" data-drawer-close></div>
  <div class="drawer-panel">
    <header class="drawer-head">
      <div>
        <span class="drawer-eyebrow">记忆</span>
        <h2>对话记忆</h2>
      </div>
      <button class="icon-btn" data-drawer-close aria-label="关闭">×</button>
    </header>
    <div class="drawer-body">...</div>
  </div>
</aside>
```

**状态**: `aria-hidden="true|false"` 切换；JS 同步 body class 防滚动。
**打开/关闭**: 任何 `data-drawer-open="<name>"` 按钮可触发；`data-drawer-close` 关闭。
**B-2 修复**: 抽屉 body 禁止孤儿空 div；内容必须从后端拉取，否则改用 `<p class="drawer-hint">` 跳转说明。

---

## 7. Toast / Banner

### 7.1 Session Banner（节假休市提示）

**Class**: `.data-gate-session-banner`，默认 `hidden`  
**配色**: amber-soft 底 + amber 35% 边 + amber 70% ink  
**用法**: 非交易日 / 节前休市时显示，动态设 `.session-banner-text` 文本。

### 7.2 Error Boundary

**Class**: `.error-boundary` + `.error-boundary-banner`  
**配色**: red-soft 底 + red 边框，red 强文  
**触发**: `window.error` / `unhandledrejection` 监听器（IIFE-1 顶部，**B-7 修复**）  
**关闭**: 点 `.error-boundary-dismiss` 隐藏 + 点 `.error-boundary-action` reload。

---

## 8. Button（按钮）

| class | 用途 | 配色 | 何时用 |
|-------|------|------|--------|
| `.primary-btn` | 主操作 | brand 底 + 白字 | 发送 / 确认 / 立即采集 |
| `.ghost-btn` | 次操作 | bg-1 底 + ink-1 字 | 预检 / 取消 / 新建对话 |
| `.ghost-btn-danger` | 危险次操作 | red 字 + red-soft hover | 清空记忆 / 二次确认 |
| `.icon-btn` | 图标按钮 | 透明 + ink-1 | 顶栏 themeToggle / drawer close |
| `.data-gate-btn-primary` | 强主操作 | brand 实心 | gate 内"立即采集" |
| `.data-gate-btn-ghost` | gate 次操作 | 透明 + ink-1 | 重新采集 / 取消 |
| `.data-gate-btn-retry` | 重试 | amber 实心 | 失败时重试数据源 |
| `.data-gate-btn-danger` | 危险 | red-soft 底 + red 字 | 清空记忆 / 删除对话 |
| `.conv-btn` | 行内 | bg-2 透明 | 对话列表项内操作 |
| `.conv-btn-danger` | 危险行内 | red-soft hover | 删除单条对话 |

**B-6 修复**: 主题切换按钮 (`#themeToggleBtn`) 必须用 `<span class="theme-icon-moon">` + `<span class="theme-icon-sun">` 双包，CSS 控显隐；不要用 `btn.textContent` 改文字。

---

## 9. Table（表格）

**Root**: `.account-table` / `.review-table`  
**位置**: 数据 tab 扫描候选 / 账户 tab 持仓  
**结构**:
```html
<table class="account-table">
  <thead><tr><th>代码</th><th>名称</th><th>...</th></tr></thead>
  <tbody>
    <tr><td>...</td><td class="is-up">+3.2%</td></tr>
  </tbody>
</table>
```

**A 股配色约定** (反直觉但正确):
- 涨 = 红 (`.is-up` → `var(--red)`)
- 跌 = 绿 (`.is-down` → `var(--green)`)

**行 hover**: bg-3  
**表头**: ink-2 + 11px + letter-spacing 0.05em uppercase

---

## 10. Speaker Card（圆桌席位）

**Root**: `.speaker-card`  
**位置**: 圆桌 tab 路线判定之下、右侧 sticky 之前  
**结构**:
```html
<article class="speaker-card is-speaking">
  <header>
    <span class="speaker-avatar"><!-- 2 字大写缩写 --></span>
    <div>
      <span class="speaker-name">PolicyAnalyst</span>
      <span class="speaker-role">政策解读</span>
    </div>
    <span class="stance-chip is-bullish">看多</span>
  </header>
  <p>...</p>
  <footer>
    <span class="ev-cite">[ev_abc123]</span>
    <small>Round 1</small>
  </footer>
</article>
```

**状态**:
- 默认: 灰边
- `.is-speaking`: brand 左边 3px + 弱 brand-soft 底
- `.is-rebutting`: 灰左边 3px（反驳 Rebuttal）+ ink-2 字

**B-9 关联**: 多个 speaker 时父容器 `.speaker-grid` 自动 padding-bottom 220（圆桌 tab 专属）。

---

## 11. Risk Meter（风控仪表）

**Root**: `.risk-meter` / `.risk-bar`  
**位置**: 圆桌 tab 右侧 sticky 侧栏  
**结构**:
```html
<div class="risk-row">
  <span class="risk-label">单票上限</span>
  <div class="risk-bar"><span class="risk-bar-fill" style="width: 60%"></span></div>
  <span class="risk-value">12%</span>
</div>
```

**配色** (按 fill 百分比切换):
- `< 60%` → green
- `60-85%` → amber  
- `> 85%` → red

**JS 钩子**: `setRiskMeter(el, value, kind)` 自动改 fill 宽度和 class。

---

## 12. Evidence Stream（证据流）

**Root**: `.evidence-board` + `.evidence-item`  
**位置**: 圆桌 tab 中部，KPI 之下  
**结构**:
```html
<div class="evidence-board">
  <article class="evidence-item is-ok">
    <span>●</span>
    <strong>板块扫描</strong>
    <small>5 通道 · 8/10 命中</small>
  </article>
  <article class="evidence-item is-warn">...</article>
  <article class="evidence-item is-err">...</article>
  <article class="evidence-item is-plan">...</article>
  <article class="evidence-item is-missing">...</article>
</div>
```

**状态** (5 态):
- `.is-ok`: green-soft + green 字
- `.is-warn`: amber-soft + amber 字
- `.is-err` / `.is-failed`: red-soft + red 字
- `.is-plan`: 虚线边
- `.is-missing`: bg-1 + ink-2 字

---

## 13. Stance Chip（立场标签）

**Root**: `.stance-chip`  
**位置**: speaker-card 右上 / 圆桌裁定表第一列  
**结构**:
```html
<span class="stance-chip is-bullish">看多</span>
```

**状态** (3 态 + 默认):
- `.is-bullish`: green 边 + green-soft 底
- `.is-bearish`: red 边 + red-soft 底
- `.is-neutral`: amber 边 + amber-soft 底
- 默认 (无修饰): ink-2 边 + 透明底（信息类）

**字号**: 11px / 600 / pill (border-radius 999px)

---

## 14. Confirm Dialog（二次确认）

**Root**: `.confirm-overlay` + `.confirm-dialog`  
**位置**: 全局（当前 1 个: 清空记忆）  
**结构**:
```html
<div class="confirm-overlay" id="clearMemoryConfirm" hidden>
  <div class="confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="...">
    <h3>确认清空全部记忆？</h3>
    <p>将永久删除 <strong>...</strong>。</p>
    <div class="confirm-actions">
      <button class="data-gate-btn-ghost" id="clearMemoryCancelBtn">取消</button>
      <button class="data-gate-btn-retry" id="clearMemoryConfirmBtn">确认清空</button>
    </div>
  </div>
</div>
```

**遮罩**: rgba(31,24,18,.55) + backdrop-filter: blur(2px)，z-index 9999。
**弹窗**: 440px max-width + radius-lg + shadow-lg。

---

## 15. Onboarding（新手引导）

**Root**: `.onboarding-modal` + `.onboarding-card`  
**结构**: 5 步 (1-5)，每步 `.onboarding-step` 含序号 + 标题 + 描述。  
**控制**: `.onboarding-dots` 5 个 span 切 `.is-active`；`onboardingPrevBtn` / `onboardingNextBtn` 切步。  
**关闭**: `.onboarding-close` (×) 或 localStorage 标记 `ata.onboardingDone`。

**B-7 关联**: 引导弹窗依赖全局 ErrorBoundary 单点定义（IIFE-1 顶部）。

---

## 16. Status Dot（顶栏状态点）

**Root**: `.status-dot`  
**位置**: topbar 中央，圆桌 / 圆桌运行中时显示  
**结构**:
```html
<span class="status-dot" id="statusDot"></span>
```

**状态** (4 态, 改 background + box-shadow):
- `.is-ok`: green 圆 + green-soft 光晕 + pulse-soft 动画
- `.is-err`: red 圆 + red-soft 光晕
- `.is-warn`: amber 圆 + amber-soft 光晕
- `.is-pending`: blue 圆 + pulse 动画

**B-10 修复**: 统一通过 `setStatusDot(kind)` helper 切换；scan SSE onopen → `is-ok`，onerror → `is-err`（仅当 readyState !== CLOSED）。

---

## 17. 反例（不要做）

| ❌ | 原因 |
|----|------|
| 直接写 `#c75f3c` 而非 `var(--brand)` | 暗主题失效 |
| `btn.textContent = '☾'` 切主题图标 | 破坏 SVG 渲染，**B-6 修复** |
| `position: sticky; top: 0` 在 flex 列容器 | 不生效，**B-8 修复**：改 `position: fixed` |
| 圆桌 tab 之外留 220px 底部死空白 | **B-9 修复**：条件 padding-bottom |
| 抽屉 body 留空 div 等 JS 填 | **B-2 修复**：改 hint 文案 |
| 5 步进度条 `.process-track` 与 gate 重复 | **B-1 修复**：删冗余进度条 |
| `phaseLabels.context` 硬编码阶段名 | **B-13 修复**：提 `PHASES` 常量 + 计算键 |
| `setTimeout(scanSSE, 100)` 切回 tab 触发多次 | 已有 dedupe；新代码先读 console.js §scan 块 |
| 圆桌 tab 之外调 `setStatusDot('is-err')` | 误导：仅 SSE 才该改点 |

---

## 18. 版本

- v1.0 — 2026-08-04 — 配套 v3.1 UI
- 维护: 任务书 `docs/issues/2026-08-round2-revision/0010-ui-design-brief.md`
- 配合: [tokens.md](./tokens.md) / [audit-fixlog.md](./audit-fixlog.md) / [mockups/](./mockups/)
