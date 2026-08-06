# Web Console 静态代码审计报告

> 范围：`src/advanced_trading_agent/web/templates/base.html` · `static/console.js` · `static/app.css` · `web/console.py`
> 方法：纯静态读，不跑浏览器/不跑测试；交叉验证 5 条已知观察 + 新发现 8 条
> 报告人：verification（被父 session 派工）· 不修，只报告

---

## 0. 已知观察交叉验证（5/5）

| # | 观察 | 结论 | 关键证据 |
|---|------|------|----------|
| O-1 | 5 tab 渲染 | ✅ 确认 | `base.html:80-112` 渲染 5 个 `[data-tab-link]`，CSS `.tab-link.is-active` (`app.css:281-299`) 高亮当前项 |
| O-2 | 两个 5 步进度条命名不一致 | ✅ 确认 + 更糟 | `base.html:135` phase-track 标 "圆桌"，`base.html:174` process-track 标 "讨论"；且 setPhase 只能更新其中一个（见 B-1） |
| O-3 | topbar 不像 sticky | ⚠️ CSS 已设 `position: sticky; top: 0; z-index: 30` (`app.css:165-167`)，且 `.app` 父级是 `min-height: 100vh; display: flex; flex-direction: column` (`app.css:138-143`) — 在 flex 列容器中 sticky 会失效/不稳定，**这恰好是用户感觉不粘的原因** |
| O-4 | 抽屉首次加载已展开 | ❌ 误报。CSS `.drawer` 默认 `pointer-events: none; transform: translateX(100%); opacity: 0` (`app.css:1289-1313`)，初始 `aria-hidden="true"` 且无 `is-open` 类 — 应正确隐藏。可能是 backdrop 半透明 (`rgba(31,24,18,0.32)`) 让人误以为展开了 |
| O-5 | 点"数据健康"后 sendBtn 变 "需解锁 →" | ✅ 确认（但原因偏离） | 不是"数据健康"chip 改的，是任何 `refreshActionButtons()` 调用（chip 点击 → 聚焦 input → 触发 line 501）都会把 `sendBtn.textContent` 从 "发送+SVG" 整段覆盖成 "需解锁 →"，**SVG 图标同时丢失**（见 B-6） |

---

## 1. 决策 / 可视化真实 Bug（13 条）

### P0 — 影响核心决策路径或视觉错乱

#### B-1 圆桌两个 5 步进度条：process-track 是死的
- **严重度**: P0
- **触发**: 任意圆桌跑起来后，下面那条"讨论"5 步永远停留在初始态，只有上面"圆桌"5 步会动
- **证据**:
  - `base.html:132-138` `.phase-track` 含 5 个 `.phase-step`（标签: 上下文/数据/**圆桌**/风控/裁定）
  - `base.html:171-177` `.process-track` 含 5 个 `.process-step`（标签: 上下文/数据/**讨论**/风控/裁定）
  - 两组节点共享同样的 `data-phase="context|data|discussion|risk|verdict"` 值
  - `console.js:1476-1487` `setPhase()` 用 `document.querySelector('[data-phase="${phase}"]')` —— **querySelector 只返回第一个匹配**（DOM 顺序：phase-track 在前），所以 process-track 上的同名节点**永远不会被更新**
  - `console.js:2201-2203` `clearRun()` 只重置 `.process-step`，**不重置 `.phase-step`** —— 一旦 phase-track 进入 is-done/is-failed，永久残留
- **修复**: 删除 process-track（`base.html:171-177`），或 setPhase 改用 `querySelectorAll` + clearRun 加 `.phase-step` 重置。**难度: 半小时**

#### B-2 审计/日志抽屉 3 个孤儿 ID：打开抽屉是空的
- **严重度**: P0
- **触发**: 顶栏点 "审计" 或 "日志" 图标 → 抽屉打开，**内容区一片空白**
- **证据**:
  - `base.html:714` `<div class="evidence-board" id="evidenceBoard-dup">`（审计抽屉内）
  - `base.html:715` `<div class="quality-panel is-empty" id="qualityPanel-dup">`
  - `base.html:732` `<div class="run-log-list" id="logsDrawerList">`（日志抽屉内）
  - `grep` console.js: **零匹配** 这 3 个 ID —— 从未 fill，从未清空
  - 真正用到的 ID 是 `evidenceBoard` / `qualityPanel` / `runLogList`（`base.html:198/322/347`），且只在圆桌主面板被填充
- **修复**: 要么在 console.js 给审计抽屉接 `runAudit` 的数据、日志抽屉接 `runLog` 数据；要么直接从 HTML 删掉这 3 个空 div。**难度: 1-2 小时（接数据）/ trivial（删）**

#### B-3 SSE `onerror` 把正常断开也标成"连接异常"，且不重连
- **严重度**: P0
- **触发**: 扫描完成后服务端主动关闭 (`api_scan_stream` yield 完 `stream_close` 后结束，见 `console.py:2829`)，浏览器**永远会触发 `onerror` 一次**（连接关闭的副作用），导致 `setScanStatusBadge('连接异常', 'is-err')` + `setScanStep('end', 'is-error')` —— **成功的扫描在 UI 上是红色错误**
- **证据**:
  - `console.js:2573-2577` `es.onerror = () => { setScanStatusBadge('连接异常', 'is-err'); setScanChannel('SSE 连接错误 (查看事件日志)'); setScanStep('end', 'is-error'); };`
  - 没有 `es.readyState` 区分（`EventSource.CLOSED = 2`），没有重连逻辑（浏览器原生 EventSource 默认会重连，但代码已经把 UI 标错，用户必须再点一次开始）
  - `console.js:2644-2650` `case 'end':` 已设置 `setScanStatusBadge` 但**没先撤销** onerror 的覆盖，导致 100ms 内 onerror 仍会跑一次
- **修复**: 收到 `end` 或 `stream_close` 事件后**先关闭 ES** 并 `setScanStatusBadge('已完成', 'is-ok')`，onerror 中检查 `es.readyState` 决定是否覆盖。**难度: 半小时**

#### B-4 `data-active-page` 与 `data-active-tab` 状态机重叠，且旧 API 残活
- **严重度**: P0
- **触发**: 点"数据源审计"被锁定 → `setActivePage('data')` (`console.js:1031`) → `body.dataset.activePage='data'`；同时 5-tab 路由在 `body.dataset.activeTab='data'`. 两个属性都叫 "data"，**任何 CSS 选择器会同时命中两种语义**
- **证据**:
  - `base.html:13` 初始 `<body data-state="idle" data-active-tab="roundtable" data-active-page="meeting">`
  - `console.js:516` 第一个 IIFE 写 `data-active-page = 'meeting'`
  - `console.js:2264` 第二个 IIFE (Layer 2-F) 写 `data-active-tab = name`
  - `console.js:662-708` `togglePanel()` + `setActivePage()` 整套旧 API 还在用（旧 v4 "panel" 概念: meeting/data/context/logs 已是 5-tab 之前的 4 卡片）
  - `console.js:2789-2800` 快捷键 `r` 调 `navigateTab` 但代码是死分支（"由用户填值后..." 注释但未实现）
- **修复**: 把 `setActivePage` / `togglePanel` 全部迁到 `navigateTab`，删旧 API。**难度: 1-2 小时**

### P1 — 影响交互但不破决策

#### B-5 阶段命名"圆桌" vs "讨论" 不一致
- **严重度**: P1
- **触发**: 视觉错乱，对照文档 / spec 难以自洽
- **证据**: `base.html:135`（phase-track 第 3 步）vs `base.html:174`（process-track 第 3 步）
- **修复**: 跟 B-1 一起合并掉一个。**难度: trivial**

#### B-6 `sendBtn` 首次刷新时 SVG 图标被吞
- **严重度**: P1
- **触发**: 页面加载后任何一次 `refreshActionButtons()`（输入/点击/聚焦），`sendBtn.textContent = armed ? '正式分析' : '需解锁 →'` —— **`textContent` 整段覆盖**，`<svg>` 子节点被删除
- **证据**:
  - `base.html:655-658` 初始 `发送 <svg>...</svg>`
  - `console.js:611-613` `sendBtn.textContent = armed ? '正式分析' : '需解锁 →';`
  - 同文件 `console.js:596` 主题切换也用 `btn.textContent = t === 'dark' ? '☀️' : '🌙';` —— `#themeToggleBtn` 在 `base.html:69-71` 有 SVG 月亮图标，**同样会被吞**
- **修复**: 改用 `btn.innerHTML` 保留 SVG；或在 HTML 改成纯文字 + 改 CSS 加伪元素。**难度: trivial**

#### B-7 ErrorBoundary 在第二个 IIFE 才注册，前面 700+ 行无保护
- **严重度**: P1
- **触发**: 第一个 IIFE（`console.js:1-2200+`）里大量 `$('xxx')` 取元素、绑事件，任何 NullRef 都只会在控制台 `console.error`，**用户不会看到任何横幅**
- **证据**:
  - `base.html:14-22` 注释明确标 "P0-1: ErrorBoundary banner"
  - `console.js:2723-2758` `window.addEventListener('error' / 'unhandledrejection')` 注册在第二个 IIFE 内（`function () { 'use strict'; ... }()` at line 2222）
  - `console.js:516-519` 第一个 IIFE 在 `initOnboarding()` 等调用前**没有**先注册 ErrorBoundary
- **修复**: 把 `showErrorBoundary`/`hideErrorBoundary`/`window.addEventListener('error')` 提到第一个 IIFE 顶部。**难度: trivial**

#### B-8 sticky topbar 在 flex 列容器里不粘
- **严重度**: P1
- **触发**: 滚动圆桌内容时，topbar + tab-nav 应该贴顶 —— 但 `.app` 是 `display: flex; flex-direction: column` + `min-height: 100vh`（`app.css:138-143`），**flex item 自身成为 scroll context** 时 sticky 失效
- **证据**:
  - `app.css:156-170` `.topbar { position: sticky; top: 0; z-index: 30; }` —— 设置正确
  - `app.css:259-268` `.tab-nav { position: sticky; top: 60px; z-index: 20; }` —— 设置正确
  - 父级 `.app` 没有任何 `overflow: hidden/auto/scroll`，但是 `min-height: 100vh` 让其成为视口大小的容器，sticky 必须找到"更高一级的滚动祖先"才能工作；body 在这里才是，但 `.app` 中间夹了一层
  - 现代浏览器在 flex 列容器内仍支持 sticky，但要求**容器高度 > 视口高度**才能滚到 sticky 触发点；此页面在 1080p 上圆桌内容往往超过一屏，但**topbar 60px + tab-nav 44px 都不是粘住状态**（用户报告的现象）
- **修复**: 把 `.topbar`/`.tab-nav` 改 `position: fixed`（已在 body 直系）+ 给 `.workspace` 加 `padding-top: 104px`；或把 `.app` 去掉 flex 用 block 布局。**难度: 半小时**

### P2 — 可观察但不影响决策

#### B-9 圆桌以外的 tab 留了 220px 死空白
- **严重度**: P2
- **触发**: 切到账户/风控/数据/复盘 tab → 底部 220px 空白（input bar 已 `display:none`，但 `.workspace` 的 `padding-bottom: 220px` 还在）
- **证据**: `app.css:148` `.workspace { padding: 20px 24px 220px; }`（无条件）+ `console.js:2282-2287` `bar.style.display = 'none'` 隐藏 input bar
- **修复**: CSS 用 `body[data-active-tab="roundtable"] .workspace { padding-bottom: 220px; }`，其它 tab 改回 24px。**难度: trivial**

#### B-10 顶栏 SSE 状态点永远 amber
- **严重度**: P2
- **触发**: 页面加载后顶栏 statusDot 永远 amber（"实时 · SSE 已连接" 文字却已说"已连接"）—— 不一致
- **证据**:
  - `base.html:42-43` `<span class="status-dot" id="statusDot"></span> <span id="statusText">实时 · SSE 已连接</span>`
  - `app.css:218-224` 默认 dot 是 `.status-dot { background: var(--amber); }`，加 `.ok`/`.err` 类才变色
  - `console.js` grep 找 `statusDot`：**0 处** —— 从未在 connect/disconnect 时改 dot 的 class
- **修复**: 复用 scan SSE 的 `onopen`/`onerror` 更新 `statusDot.classList`。**难度: trivial**

#### B-11 快捷键 `r` 的"启动圆桌"分支是死代码
- **严重度**: P2
- **触发**: 按 r 切到 roundtable，但 `previewBtn` / `streamRoundtable` 检查永远不通过
- **证据**: `console.js:2789-2800` `if (e.key === 'r' || e.key === 'R') { ... if (sendBtn && !sendBtn.disabled && typeof streamRoundtable !== 'undefined') { // 由用户填值后, 这里只是切到 roundtable } }` —— 整段是空操作；`streamRoundtable` 在 IIFE 内未挂到 window
- **修复**: 要么真正实现自动 preview，要么把 `navigateTab('roundtable', true)` 后 return。**难度: trivial**

#### B-12 `evidenceBoard` 在路由切换 + reset 后被改 innerHTML
- **严重度**: P2
- **触发**: 第一次 sendBtn 点击 → `clearRun()` 不重置 evidenceBoard / rtData / etfRecommendationPanel —— 上一轮的数据**残留在 DOM**，新会话开始时短暂显示旧结论
- **证据**:
  - `console.js:2175-2207` `clearRun()` 只 reset 6 处，没有 `evidenceBoard.innerHTML = ...` / `rtData.innerHTML = ...`
  - `console.js:2197-2199` `intentPanel.innerHTML = ...` 被重置了，但 sibling 的 evidenceBoard 没动
  - `setActivePage('data')` 在 audit 锁定时（line 1031）跳到 data 卡片，但没清原页内容
- **修复**: `clearRun()` 加 `evidenceBoard.innerHTML = '<div class="discussion-empty compact">...</div>';` 等 3 行。**难度: trivial**

#### B-13 `data-phase` 全部硬编码，phase 字符串跟 spec 解耦
- **严重度**: P2
- **触发**: 改一处 phase 名字要扫 4 个文件
- **证据**: `phaseLabels` 在 `console.js:282-288`；setPhase 的入参 `context/data/discussion/risk/verdict` 散落在 11 处调用（grep 命中 lines 902, 926, 1058, 1091, 1095, 1103, 1124, 1162, 1181, 1199, 1221, 1238, 1254-1256, 1730）；HTML `data-phase` 字面量在 `base.html:133-137, 172-176`
- **修复**: 提一个 `PHASES = { CONTEXT, DATA, DISCUSSION, RISK, VERDICT }` 常量。**难度: 半小时**

---

## 2. 后端 API 关键事实（只读，不修）

| 端点 | 方法 | 入参（关键字段） | 返回 schema（顶层） | 备注 |
|------|------|------------------|---------------------|------|
| `/api/v1/roundtable/run` | POST | `{q, trade_date?, conversation_id?, live_confirmed}` + header `X-LLM-Provider/Model/API-Key` | SSE 流：`intent_meta`/`session_meta`/`data_start`/`data_source`/`agent_speak`/`agent_done`/`verdict`/`error` | **用户提到的 `/roundtable/post` 不存在**，实际是 `/run`；**body 不接受 `api_key`**，必须走 header（`console.py:2267-2274`） |
| `/api/v1/roundtable/preview` | GET | `q`（必填）, `trade_date?` | JSON `{intent, label, ticker, sector, data_scope, route, data_plan, reason}` | 纯分类，不调 LLM（`console.py:2328-2333`） |
| `/api/v1/roundtable/audit` | POST | `{trade_date, live_confirmed}` | SSE：`session_meta`/`data_source`/`audit_complete`/`error`；`live_confirmed=false` 返回 `type=locked` | `live_confirmed=false` 走 `type=locked` 软锁（`console.py:2217-2224`），200 不是 401 |
| `/api/v1/risk/snapshot` | GET | 无 | `{score: 0-100, level: ok/warn/err, indicators[5], thresholds}`（`console.py:2557-2711`） | 5 指标: single_position / industry_concentration / valuation / stop_loss / daily_drawdown；**`valuation_pct` 缺失时返回 `null` + `status: "none"`，不要兜底成数字** |
| `/api/v1/data/health` | GET | `trade_date?` | `{requested_date, trade_date, effective_trade_date, overall_status, coverage: {...}, issues: [...], spot: {...}}`（`data_health.py:205+`） | **不走 envelope**：envelope middleware 在 `application/json` 时包装，但 `/data/health` 返 JSON —— 实际会包成 `{ok:true, data:{...}, meta:{request_id,took_ms}}`；前端 `fetchJsonCached` (`console.js:2338`) 已 unwrap |

---

## 3. 验收自查

- [x] 13 个独立问题（≥ 8）
- [x] 每条带 `file:line` 引用
- [x] P0 / P1 / P2 区分
- [x] 修复难度：trivial / 半小时 / 1-2 小时 / 大改动
- [x] 5 条已知观察全部交叉验证（含 1 条误报 + 1 条部分偏离）
- [x] 后端 API 关键 schema 列出
- [x] **未改任何项目文件**（仅写本报告到 `docs/research/`）
