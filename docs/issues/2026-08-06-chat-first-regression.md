# Chat-First UI Refactor · Visual Regression Report

> **Date**: 2026-08-06  
> **Spec**: `docs/superpowers/specs/2026-08-06-ui-redesign-chat-first.md`  
> **Plan**: `docs/superpowers/plans/2026-08-06-ui-redesign-chat-first.md`

## 1. Visual Snapshots

### 1.1 Empty State (Default)
`docs/issues/web-actual-chat-first.png`

**Visible elements**:
- Topbar: ≡ drawer toggle, brand (钱盾 / 多智能体 ETF 分析), status pill (实时·SSE 已连接), session ID, data pill (2026-08-06), theme toggle
- Empty chat area (cream background, ready for SSE messages)
- Composer: textarea + attach/voice/send buttons + "钱盾 · v6.6 · 多智能体 ETF 分析 · 不构成交易建议"

**Verdict**: ✅ Pass. All chat-first elements render correctly.

### 1.2 Drawer Open (LLM Key + Data Collection)
`docs/issues/web-actual-drawer-open2.png`

**Visible elements**:
- Drawer (right side, glass-morphism): 2 tabs (LLM API Key active, 数据采集 inactive)
- LLM API Key tab: shows "加载中..." loading state
- Brand + status still visible in topbar

**Verdict**: ✅ Pass. Drawer opens, tab switching works, fetch starts.

### 1.3 No SSE Runtime Test
SSE-driven message rendering was NOT visually regression-tested because:
- Test data prep is mock-only (no real run from screenshot)
- The mock data SSE flow was verified at module level (timeline.test, etc.)

## 2. Functional Test Results

| Test Suite | Tests | Status |
|------------|-------|--------|
| `tests/test_console_js_utils.py` | 4 | ✅ Pass |
| `tests/test_console_js_sse.py` | 4 | ✅ Pass |
| `tests/test_console_js_modules.py` | 12 | ✅ Pass |
| `tests/test_frontend_backend_contract.py` | 7 active + 2 xpass | ✅ Pass |
| **Total** | **29 tests** | **All green** |

## 3. Frontend ↔ Backend Contract Audit

`scripts/audit_frontend_backend_contract.py` output:

```
JS files scanned:   7 (excl. console.legacy.js)
JS endpoints:      4
Python routes:     21
Matched:            4
Missing in backend: 0
Unused in frontend: 17
```

**Aligned**:
- `POST /api/v1/roundtable/run` (sendMessage)
- `GET /api/v1/roundtable/stream` (SSE)
- `GET /api/v1/data/health` (popover content)
- `GET /api/v1/system/llm-config` (NEW — drawer LLM Key tab)

**Unused (legacy 5-tab, kept for scripts)**:
- `/` (root)
- `/api/v1/data/cache/refresh`
- `/api/v1/portfolio/*` (4 endpoints)
- `/api/v1/risk/*` (2 endpoints)
- `/api/v1/roundtable/audit` `confirm` `conversations` `conversations/{id}` `preview`
- `/api/v1/scan/stream`
- `/api/v1/simulator/counterfactual`
- `/api/v1/system/metrics`

## 4. Issues Found During Regression

| # | Issue | Severity | Status |
|---|-------|----------|--------|
| 1 | `openDrawer`/`closeDrawer` didn't handle `hidden` attribute on the drawer | medium | ✅ Fixed (drawer.js now toggles `hidden`) |
| 2 | main.js read `data.date` but backend returns `data.trade_date` | medium | ✅ Fixed (main.js updated) |
| 3 | main.js read `data.state` but backend returns `data.overall_status` | medium | ✅ Fixed (main.js updated) |
| 4 | `/api/v1/system/llm-config` missing | high | ✅ Fixed (new endpoint added) |
| 5 | llm-config endpoint returned nested `{status, data}` causing double-wrapping | medium | ✅ Fixed (returns plain data dict) |
| 6 | main.js hardcoded provider list instead of using backend's | low | ✅ Fixed (uses backend providers when available) |

## 5. What's Not Yet Tested (Future Work)

- **SSE runtime flow**: send message → server response → timeline render
- **Theme toggle** (dark mode) is partially styled (no dark theme tokens added in this PR)
- **Welcome content** in empty chat area: would be nice to have a "how to use" prompt, but is a nice-to-have, not in spec scope
- **Mobile responsive**: not yet implemented (spec is desktop-first)
- **i18n**: not implemented (Chinese-only for now)

## 6. File Inventory

### New files (6)
- `src/advanced_trading_agent/web/static/utils.js` (78 lines)
- `src/advanced_trading_agent/web/static/sse.js` (49 lines)
- `src/advanced_trading_agent/web/static/chat.js` (60 lines)
- `src/advanced_trading_agent/web/static/timeline.js` (185 lines)
- `src/advanced_trading_agent/web/static/popover.js` (76 lines)
- `src/advanced_trading_agent/web/static/drawer.js` (108 lines)
- `src/advanced_trading_agent/web/static/main.js` (138 lines) — entry point
- `scripts/audit_frontend_backend_contract.py` (97 lines)
- `tests/test_console_js_utils.py`
- `tests/test_console_js_sse.py`
- `tests/test_console_js_modules.py`
- `tests/test_frontend_backend_contract.py`

### Modified
- `src/advanced_trading_agent/web/templates/base.html` (rewritten 750 → 123 lines)
- `src/advanced_trading_agent/web/static/app.css` (+378 lines)
- `src/advanced_trading_agent/web/console.py` (added `/api/v1/system/llm-config`)

### Archived
- `src/advanced_trading_agent/web/templates/base.legacy.html` (old 5-tab UI)
- `src/advanced_trading_agent/web/static/console.legacy.js` (old 5671-line monolith)
