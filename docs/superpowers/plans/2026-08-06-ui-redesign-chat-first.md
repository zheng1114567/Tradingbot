# UI Redesign · Chat-First 单视图重构 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 5 tab UI 重构为单一 chat-first 视图（深度思考时间轴 + VERDICT + 最终回复），账户/风控下沉到右侧抽屉 2 tab（LLM Key + 数据采集）。

**Architecture:**
- 拆 `console.js` (5671 行) → 6 模块（chat / timeline / popover / drawer / sse / utils）
- 重写 `base.html` + `app.css` 顶层 chat-first 布局
- 17 处 emoji → SVG 图标（Lucide 风格线条）
- SSE 事件驱动 timeline 渲染（Market/Event/Analysis/Risk/Moderator 5 角色入场 + VERDICT climax + 最终回复 callouts）
- 抽屉：玻璃磨砂 + 2 tab
- Popover：右上角状态点 click/hover 展开
- 入场动画：staggered 7 段，终帧持续微动

**Tech Stack:** vanilla JS + 渐进增强（无新框架）、CSS3（backdrop-filter / conic-gradient / clip-path）、SVG 内联、Playwright 截图验证、pytest 契约测试

---

## File Structure（本次重构触碰的文件）

```
src/advanced_trading_agent/web/
├── templates/
│   └── base.html                          [MODIFY] 删 5 tab, 加 chat-first 容器
├── static/
│   ├── app.css                             [MODIFY] 加 glass / timeline / verdict / drawer 样式
│   └── console.js                          [SPLIT] 拆为 6 模块
│       ├── chat.js                         [NEW]   用户/助手消息 + 输入框
│       ├── timeline.js                     [NEW]   深度思考时间轴 + VERDICT
│       ├── popover.js                       [NEW]   数据采集 popover
│       ├── drawer.js                       [NEW]   抽屉 (LLM Key + 数据采集)
│       ├── sse.js                          [NEW]   SSE 监听 + 重连
│       └── utils.js                        [NEW]   通用工具 (chip 生成, 时间格式化)

tests/
├── test_console_js_chat.py                 [NEW]
├── test_console_js_timeline.py             [NEW]
├── test_console_js_popover.py              [NEW]
├── test_console_js_drawer.py               [NEW]
├── test_console_js_sse.py                  [NEW]
├── test_console_js_utils.py                [NEW]
├── test_frontend_backend_contract.py       [NEW]   契约快照测试
└── test_console_js_integration.py         [NEW]   端到端

docs/research/
└── frontend-backend-contract-2026-08-06.md [NEW]   契约审计差异表
```

---

## Phase 1: 模块拆分 (console.js → 6 模块)

### Task 1: 审计 console.js 当前结构

**Files:**
- Read: `src/advanced_trading_agent/web/static/console.js`

- [ ] **Step 1: 列出所有顶级函数/变量**

```bash
grep -nE "^(function |const |let |var |class )" src/advanced_trading_agent/web/static/console.js | head -100
```

- [ ] **Step 2: 列出所有事件监听器**

```bash
grep -nE "addEventListener|EventSource|fetch\(" src/advanced_trading_agent/web/static/console.js | head -50
```

- [ ] **Step 3: 列出所有 DOM 操作 ID**

```bash
grep -oE "getElementById\(['\"][^'\"]+" src/advanced_trading_agent/web/static/console.js | sort -u
```

- [ ] **Step 4: 输出审计报告到 stdout**

```bash
echo "=== 顶级函数 ===" > /tmp/console-audit.txt
grep -nE "^function " src/advanced_trading_agent/web/static/console.js >> /tmp/console-audit.txt
echo "=== 事件监听器 ===" >> /tmp/console-audit.txt
grep -nE "addEventListener|new EventSource" src/advanced_trading_agent/web/static/console.js >> /tmp/console-audit.txt
echo "=== DOM IDs ===" >> /tmp/console-audit.txt
grep -oE "getElementById\(['\"][^'\"]+" src/advanced_trading_agent/web/static/console.js | sort -u >> /tmp/console-audit.txt
cat /tmp/console-audit.txt
```

- [ ] **Step 5: Commit 审计**

```bash
git add docs/research/console-js-audit.md
git commit -m "docs: audit current console.js structure for chat-first refactor"
```

---

### Task 2: 创建 utils.js 模块（无依赖）

**Files:**
- Create: `src/advanced_trading_agent/web/static/utils.js`
- Create: `tests/test_console_js_utils.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_console_js_utils.py
"""Tests for web/static/utils.js — pure JS helpers extracted from console.js."""
import json
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UTILS = REPO / "src/advanced_trading_agent/web/static/utils.js"

def _extract(name):
    """Extract a named export from utils.js via simple text slicing."""
    text = UTILS.read_text(encoding="utf-8")
    start = text.find(f"export function {name}")
    assert start != -1, f"missing export function {name}"
    depth = 0
    for i in range(start, len(text)):
        c = text[i]
        if c == "{": depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    return text[start:end]

def _run(js):
    proc = subprocess.run(
        ["node", "-e", js], capture_output=True, text=True, timeout=10
    )
    return proc

def test_format_stance_chips_recommend():
    js = f"""
    const {{ formatStanceChip }} = eval({json.dumps(_extract('formatStanceChip'))});
    const html = formatStanceChip('RECOMMEND');
    if (!html.includes('green') || !html.includes('RECOMMEND')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_format_stance_chip_neutral():
    js = f"""
    const {{ formatStanceChip }} = eval({json.dumps(_extract('formatStanceChip'))});
    const html = formatStanceChip('neutral');
    if (!html.includes('neutral')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_format_elapsed_seconds():
    js = f"""
    const {{ formatElapsed }} = eval({json.dumps(_extract('formatElapsed'))});
    if (formatElapsed(45) !== '45s') process.exit(1);
    if (formatElapsed(125) !== '2:05') process.exit(1);
    if (formatElapsed(3725) !== '1:02:05') process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_escape_html():
    js = f"""
    const {{ escapeHtml }} = eval({json.dumps(_extract('escapeHtml'))});
    if (escapeHtml('<script>') !== '&lt;script&gt;') process.exit(1);
    if (escapeHtml('a&b') !== 'a&amp;b') process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_role_color():
    js = f"""
    const {{ roleColor }} = eval({json.dumps(_extract('roleColor'))});
    if (roleColor('market') !== '#5a7a8a') process.exit(1);
    if (roleColor('risk') !== '#a85046') process.exit(1);
    if (roleColor('unknown') !== '#9c8e7c') process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
```

- [ ] **Step 2: 运行测试，验证失败**

```bash
pytest tests/test_console_js_utils.py -v
```

Expected: 5 tests FAIL with "missing export function X"

- [ ] **Step 3: 实现 utils.js**

```javascript
// src/advanced_trading_agent/web/static/utils.js
// Pure JS helpers extracted from console.js. No side effects, no DOM access.

const ROLE_COLORS = {
  market: '#5a7a8a',   // blue
  event: '#7a5a7a',    // violet
  analysis: '#4f7558', // green
  risk: '#a85046',     // red
  moderator: '#b48142', // amber
  unknown: '#9c8e7c',
};

export function roleColor(role) {
  return ROLE_COLORS[role] || ROLE_COLORS.unknown;
}

const STANCE_STYLES = {
  RECOMMEND: { bg: 'rgba(79,117,88,0.12)', color: '#4f7558', border: 'rgba(79,117,88,0.35)', mark: '▲' },
  WATCH:     { bg: 'rgba(180,129,66,0.12)', color: '#b48142', border: 'rgba(180,129,66,0.35)', mark: '●' },
  REJECT:    { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '▼' },
  NEUTRAL:   { bg: 'rgba(108,117,125,0.10)', color: '#6b5d4d', border: 'rgba(108,117,125,0.25)', mark: '—' },
  DOWNGRADE: { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '↓' },
  VETO:      { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '✕' },
};

export function formatStanceChip(stance) {
  const s = STANCE_STYLES[stance] || STANCE_STYLES.NEUTRAL;
  const key = (stance || 'NEUTRAL').toLowerCase();
  return `<span class="stance ${key}" style="background:${s.bg};color:${s.color};border:1px solid ${s.border}">${s.mark} ${stance}</span>`;
}

export function formatElapsed(seconds) {
  seconds = Math.max(0, Math.floor(seconds || 0));
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  if (h > 0) return `${h}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`;
  if (m > 0) return `${m}:${String(s).padStart(2,'0')}`;
  return `${s}s`;
}

export function escapeHtml(s) {
  if (s == null) return '';
  return String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function fmtNum(n, digits = 3) {
  if (n == null || isNaN(n)) return '—';
  return Number(n).toFixed(digits);
}

export function debounce(fn, ms = 200) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

export function throttle(fn, ms = 100) {
  let last = 0;
  return (...args) => {
    const now = Date.now();
    if (now - last >= ms) { last = now; fn(...args); }
  };
}
```

- [ ] **Step 4: 运行测试，验证通过**

```bash
pytest tests/test_console_js_utils.py -v
```

Expected: 5 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/advanced_trading_agent/web/static/utils.js tests/test_console_js_utils.py
git commit -m "feat(web): extract utils.js — pure JS helpers (chip, elapsed, escape, roleColor)"
```

---

### Task 3: 创建 sse.js 模块（SSE 监听 + 重连）

**Files:**
- Create: `src/advanced_trading_agent/web/static/sse.js`
- Create: `tests/test_console_js_sse.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_console_js_sse.py
"""Tests for sse.js — EventSource wrapper with reconnect."""
import json
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SSE = REPO / "src/advanced_trading_agent/web/static/sse.js"

def _extract(name):
    text = SSE.read_text(encoding="utf-8")
    start = text.find(f"export function {name}")
    assert start != -1
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{": depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0: return text[start:i+1]
    raise AssertionError("unbalanced braces")

def _run(js):
    proc = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
    return proc

def test_parses_data_only_event():
    js = f"""
    const {{ parseSSEEvent }} = eval({json.dumps(_extract('parseSSEEvent'))});
    const raw = 'data: {{\"type\":\"test\",\"foo\":1}}\\n\\n';
    const ev = parseSSEEvent(raw);
    if (!ev || ev.type !== 'test' || ev.foo !== 1) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_returns_null_for_comment_only():
    js = f"""
    const {{ parseSSEEvent }} = eval({json.dumps(_extract('parseSSEEvent'))});
    const raw = ': keepalive\\n\\n';
    const ev = parseSSEEvent(raw);
    if (ev !== null) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_handles_multiline_data():
    js = f"""
    const {{ parseSSEEvent }} = eval({json.dumps(_extract('parseSSEEvent'))});
    const raw = 'data: {{\"a\":1}}\\ndata: {{\"b\":2}}\\n\\n';
    const ev = parseSSEEvent(raw);
    if (ev.a !== 1 || ev.b !== 2) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
```

- [ ] **Step 2: 运行测试，验证失败**

```bash
pytest tests/test_console_js_sse.py -v
```

Expected: 3 tests FAIL

- [ ] **Step 3: 实现 sse.js**

```javascript
// src/advanced_trading_agent/web/static/sse.js
// SSE EventSource wrapper with auto-reconnect and event parsing.

/**
 * Parse a raw SSE event block (terminated by blank line) into a JSON object.
 * Returns null for comment-only / heartbeat blocks.
 */
export function parseSSEEvent(raw) {
  if (!raw || raw.trim() === '') return null;
  const lines = raw.split(/\r?\n/);
  const dataLines = [];
  for (const line of lines) {
    if (line.startsWith(':')) continue;            // SSE comment
    if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
    else if (line.startsWith('event:')) continue;  // we use named events
    else if (line.startsWith('id:')) continue;
  }
  if (dataLines.length === 0) return null;
  const joined = dataLines.join('\n');
  try { return JSON.parse(joined); } catch (e) { return null; }
}

/**
 * Connect to an SSE endpoint with exponential-backoff reconnect.
 * @param {string} url
 * @param {(event: object) => void} onEvent
 * @returns {{ close: () => void }}
 */
export function connectSSE(url, onEvent) {
  let es = null;
  let attempt = 0;
  let closed = false;
  let buffer = '';

  const open = () => {
    if (closed) return;
    es = new EventSource(url);
    es.onmessage = (e) => {
      buffer += e.data + '\n';
      // split on blank lines
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() || '';
      for (const block of blocks) {
        const ev = parseSSEEvent(block);
        if (ev) { attempt = 0; onEvent(ev); }
      }
    };
    es.onerror = () => {
      if (closed) return;
      es.close();
      const delay = Math.min(1000 * Math.pow(2, attempt), 30000);
      attempt++;
      setTimeout(open, delay);
    };
  };

  open();
  return {
    close() { closed = true; if (es) es.close(); },
  };
}
```

- [ ] **Step 4: 运行测试，验证通过**

```bash
pytest tests/test_console_js_sse.py -v
```

Expected: 3 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/advanced_trading_agent/web/static/sse.js tests/test_console_js_sse.py
git commit -m "feat(web): extract sse.js — SSE wrapper with reconnect + event parser"
```

---

### Task 4: 创建 chat.js 模块（消息容器 + 输入框）

**Files:**
- Create: `src/advanced_trading_agent/web/static/chat.js`
- Create: `tests/test_console_js_chat.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_console_js_chat.py
import json, subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CHAT = REPO / "src/advanced_trading_agent/web/static/chat.js"

def _extract(name):
    text = CHAT.read_text(encoding="utf-8")
    start = text.find(f"export function {name}")
    assert start != -1
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{": depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0: return text[start:i+1]
    raise AssertionError

def _run(js):
    return subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)

def test_render_user_message():
    js = f"""
    const {{ renderUserMessage }} = eval({json.dumps(_extract('renderUserMessage'))});
    const html = renderUserMessage('hello');
    if (!html.includes('hello')) process.exit(1);
    if (!html.includes('msg user')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_render_assistant_placeholder():
    js = f"""
    const {{ renderAssistantPlaceholder }} = eval({json.dumps(_extract('renderAssistantPlaceholder'))});
    const html = renderAssistantPlaceholder('msg-123');
    if (!html.includes('msg-123')) process.exit(1);
    if (!html.includes('bot')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
```

- [ ] **Step 2: 运行测试，验证失败**

```bash
pytest tests/test_console_js_chat.py -v
```

Expected: FAIL

- [ ] **Step 3: 实现 chat.js**

```javascript
// src/advanced_trading_agent/web/static/chat.js
// Chat container — user/assistant message rendering + composer.

export function renderUserMessage(text) {
  const safe = String(text || '').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  return `
    <div class="msg user">
      <div class="avatar user">U</div>
      <div class="bubble">${safe}</div>
    </div>`;
}

export function renderAssistantPlaceholder(conversationId) {
  return `
    <div class="msg bot" data-conversation-id="${conversationId}">
      <div class="avatar bot">AI</div>
      <div class="bubble placeholder">
        <span class="thinking-dots"><span></span><span></span><span></span></span>
        正在思考…
      </div>
    </div>`;
}

export function appendUserMessage(text) {
  const container = document.getElementById('chatScroll');
  if (!container) return;
  container.insertAdjacentHTML('beforeend', renderUserMessage(text));
  scrollToBottom();
}

export function appendAssistantPlaceholder(conversationId) {
  const container = document.getElementById('chatScroll');
  if (!container) return;
  container.insertAdjacentHTML('beforeend', renderAssistantPlaceholder(conversationId));
  scrollToBottom();
}

export function scrollToBottom() {
  const c = document.getElementById('chatScroll');
  if (c) c.scrollTop = c.scrollHeight;
}

export function initComposer(onSend) {
  const textarea = document.getElementById('composerTextarea');
  const sendBtn = document.getElementById('composerSend');
  if (!textarea || !sendBtn) return;

  const submit = () => {
    const text = textarea.value.trim();
    if (!text) return;
    textarea.value = '';
    textarea.style.height = 'auto';
    onSend(text);
  };

  sendBtn.addEventListener('click', submit);
  textarea.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submit(); }
  });
  textarea.addEventListener('input', () => {
    textarea.style.height = 'auto';
    textarea.style.height = Math.min(textarea.scrollHeight, 160) + 'px';
  });
}
```

- [ ] **Step 4: 运行测试，验证通过**

```bash
pytest tests/test_console_js_chat.py -v
```

Expected: 2 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/advanced_trading_agent/web/static/chat.js tests/test_console_js_chat.py
git commit -m "feat(web): extract chat.js — user/assistant messages + composer"
```

---

### Task 5: 创建 timeline.js 模块（深度思考 + VERDICT）

**Files:**
- Create: `src/advanced_trading_agent/web/static/timeline.js`
- Create: `tests/test_console_js_timeline.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_console_js_timeline.py
import json, subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TL = REPO / "src/advanced_trading_agent/web/static/timeline.js"

def _extract(name):
    text = TL.read_text(encoding="utf-8")
    start = text.find(f"export function {name}")
    assert start != -1
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{": depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0: return text[start:i+1]
    raise AssertionError

def _run(js):
    return subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)

def test_render_role_node_market">
    js = f"""
    const {{ renderRoleNode }} = eval({json.dumps(_extract('renderRoleNode'))});
    const html = renderRoleNode({{ role: 'market', stance: 'RECOMMEND', summary: '资金流入明显', sources: ['行情×3'], conf: 0.82, ts: '14:32:01' }});
    if (!html.includes('Market')) process.exit(1);
    if (!html.includes('RECOMMEND')) process.exit(1);
    if (!html.includes('资金流入明显')) process.exit(1);
    if (!html.includes('14:32:01')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_render_round_divider():
    js = f"""
    const {{ renderRoundDivider }} = eval({json.dumps(_extract('renderRoundDivider'))});
    const html = renderRoundDivider(2);
    if (!html.includes('ROUND 2')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_render_verdict_card">
    js = f"""
    const {{ renderVerdictCard }} = eval({json.dumps(_extract('renderVerdictCard'))});
    const html = renderVerdictCard({{
        decision: 'RECOMMEND',
        pressure: 'upgrade',
        confidence: 0.78,
        votes: {{ recommend: 4, watch: 1, neutral: 1 }},
        reasoning: '资金面+技术面双重支持',
        sources: [{{ text: '资金 +2', up: true }}, {{ text: '波动率 -1', up: false }}],
    }});
    if (!html.includes('RECOMMEND')) process.exit(1);
    if (!html.includes('0.78')) process.exit(1);
    if (!html.includes('资金面')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_render_final_reply_callout():
    js = f"""
    const {{ renderCallout }} = eval({json.dumps(_extract('renderCallout'))});
    const html = renderCallout('point', '关键观点', '建议关注 <em>新能源</em>', '📌');
    if (!html.includes('关键观点')) process.exit(1);
    if (!html.includes('point')) process.exit(1);
    if (!html.includes('新能源')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
```

- [ ] **Step 2: 运行测试，验证失败**

```bash
pytest tests/test_console_js_timeline.py -v
```

Expected: 4 tests FAIL

- [ ] **Step 3: 实现 timeline.js**

```javascript
// src/advanced_trading_agent/web/static/timeline.js
// Deep thinking timeline + VERDICT climax card + final reply callouts.

const ROLE_ICONS = {
  market: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="20" x2="20" y2="20"/><rect x="6" y="13" width="3" height="7"/><rect x="11" y="9" width="3" height="11"/><rect x="16" y="5" width="3" height="15"/></svg>',
  event: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/><line x1="6" y1="9" x2="18" y2="9"/><line x1="6" y1="13" x2="18" y2="13"/><line x1="6" y1="17" x2="12" y2="17"/></svg>',
  analysis: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3,18 8,12 13,15 21,5"/><polyline points="15,5 21,5 21,11"/></svg>',
  risk: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L4 6v6c0 5.5 3.8 10.7 8 12 4.2-1.3 8-6.5 8-12V6z"/><line x1="8" y1="11" x2="16" y2="11"/><line x1="8" y1="14" x2="16" y2="14"/></svg>',
  moderator: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 1.5l2.6 7.4 7.4 2.6-7.4 2.6L12 21.5l-2.6-7.4L2 11.5l7.4-2.6z"/></svg>',
};

const ROLE_NAMES = {
  market: 'Market', event: 'Event', analysis: 'Analysis',
  risk: 'Risk', moderator: 'Moderator',
};

export function renderRoleNode({ role, stance, summary, sources = [], conf, ts, round = 1 }) {
  const icon = ROLE_ICONS[role] || '';
  const name = ROLE_NAMES[role] || role;
  const stanceKey = (stance || 'NEUTRAL').toLowerCase();
  const stanceStyle = {
    RECOMMEND: { bg: 'rgba(79,117,88,0.12)', color: '#4f7558', border: 'rgba(79,117,88,0.35)', mark: '▲' },
    WATCH:     { bg: 'rgba(180,129,66,0.12)', color: '#b48142', border: 'rgba(180,129,66,0.35)', mark: '●' },
    REJECT:    { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '▼' },
    NEUTRAL:   { bg: 'rgba(108,117,125,0.10)', color: '#6b5d4d', border: 'rgba(108,117,125,0.25)', mark: '—' },
    DOWNGRADE: { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '↓' },
    VETO:      { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '✕' },
  }[stance] || { bg: 'rgba(108,117,125,0.10)', color: '#6b5d4d', border: 'rgba(108,117,125,0.25)', mark: '—' };
  const sourcesHtml = sources.slice(0, 4).map(s => `<span class="tl-source">${s}</span>`).join('');
  const confBar = conf != null ? `<span class="tl-confidence">置信度 <span class="conf-bar" data-c="${conf}"></span> ${conf.toFixed(2)}</span>` : '';
  const roundTag = round > 1 ? `<span class="round-tag">${round === 2 ? '2nd' : round}</span>` : '';
  return `
    <div class="tl-item ${role}">
      <div class="tl-row1">
        <span class="tl-role"><span class="role-icon ${role}">${icon}</span>${name}${roundTag}</span>
        <span class="stance ${stanceKey}" style="background:${stanceStyle.bg};color:${stanceStyle.color};border:1px solid ${stanceStyle.border}">${stanceStyle.mark} ${stance || 'neutral'}</span>
        <span class="tl-time">${ts || ''}</span>
      </div>
      <div class="tl-sum">${summary || ''}</div>
      <div class="tl-meta-row">${sourcesHtml}${confBar}</div>
    </div>`;
}

export function renderRoundDivider(round) {
  const label = round === 1 ? '独立报告' : round === 2 ? 'Moderator 追问' : `Round ${round}`;
  return `<div class="round-divider" data-round="${round}"><span class="badge">ROUND ${round} · ${label}</span></div>`;
}

export function renderModeratorQuestion(text, ts) {
  return `
    <div class="tl-item moderator-q">
      <div class="tl-row1">
        <span class="tl-role"><span class="role-icon moderator">${ROLE_ICONS.moderator}</span>Moderator</span>
        <span style="font-size:10.5px;background:rgba(180,129,66,0.12);color:#b48142;padding:2px 8px;border-radius:4px;font-weight:700">❓ 追问</span>
        <span class="tl-time">${ts || ''}</span>
      </div>
      <div class="tl-sum" style="font-style:italic;color:var(--ink-2)">${text || ''}</div>
    </div>`;
}

export function renderVerdictCard({ decision, pressure, confidence, votes = {}, sources = [], reasoning }) {
  const arrow = pressure === 'upgrade' ? '↑' : pressure === 'downgrade' ? '↓' : '→';
  const arrowColor = pressure === 'upgrade' ? 'var(--green)' : pressure === 'downgrade' ? 'var(--red)' : 'var(--ink-2)';
  const sourcesHtml = sources.map(s =>
    `<span class="src ${s.up ? 'up' : 'down'}">${s.text}</span>`
  ).join('');
  const total = (votes.recommend || 0) + (votes.watch || 0) + (votes.neutral || 0);
  const tallies = total > 0 ? `${votes.recommend || 0} REC · ${votes.watch || 0} WAT · ${votes.neutral || 0} NEU` : '';
  return `
    <article class="verdict-card">
      <header class="verdict-head">
        <div class="icon-wrap">🎯</div>
        <div>
          <h3 style="margin-bottom:2px">圆桌裁定</h3>
          <div style="font-size:11px;color:var(--ink-3);font-family:ui-monospace,monospace">Moderator final</div>
        </div>
        <span class="badge-large">▲ ${decision}</span>
      </header>
      <div class="vote-tally">
        <span class="label">投票</span>
        <div class="vote-bars">
          ${votes.recommend ? `<div class="vote-bar recommend" style="flex:${votes.recommend}">${votes.recommend}</div>` : ''}
          ${votes.watch ? `<div class="vote-bar watch" style="flex:${votes.watch}">${votes.watch}</div>` : ''}
          ${votes.neutral ? `<div class="vote-bar neutral" style="flex:${votes.neutral}">${votes.neutral}</div>` : ''}
        </div>
        <span style="font-family:ui-monospace,monospace;font-size:11px;color:var(--ink-2);font-variant-numeric:tabular-nums">${tallies}</span>
      </div>
      <div class="verdict-row">
        <span class="lbl">置信度</span>
        <div class="gauge"><div class="fill" style="width:${(confidence || 0) * 100}%"></div></div>
        <span class="val">${(confidence || 0).toFixed(2)}</span>
      </div>
      <div class="verdict-callout">
        <div class="head">Moderator 推理</div>
        <div>${reasoning || ''}</div>
      </div>
      <div class="pressure-row">
        <span class="arrow-up" style="color:${arrowColor}">${arrow}</span>
        <strong style="color:var(--ink-1)">${pressure || 'neutral'}</strong>
        <span class="src-list">${sourcesHtml}</span>
      </div>
    </article>`;
}

export function renderCallout(type, title, body, iconHtml) {
  return `
    <div class="callout ${type}">
      <span class="ico">${iconHtml || ''}</span>
      <div class="body">
        <strong>${title || ''}</strong><br>
        ${body || ''}
      </div>
    </div>`;
}

export function renderFinalReply({ summary, recommendations, risk_warnings, action_items }) {
  const callouts = [];
  if (summary) callouts.push(renderCallout('point', '关键观点', summary,
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l3 7h7l-5.5 4.5L18 22l-6-4.5L6 22l1.5-8.5L2 9h7z"/></svg>'));
  if (risk_warnings) callouts.push(renderCallout('warn', '风险提示', risk_warnings,
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.3 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.7 3.86a2 2 0 0 0-3.4 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12" y2="17.01"/></svg>'));
  if (action_items) callouts.push(renderCallout('action', '行动建议', action_items,
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>'));
  return `
    <article class="final-reply">
      <header class="final-head">
        <span class="icon-wrap">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>
        </span>
        <span>钱盾 · 助手回复</span>
      </header>
      ${callouts.join('')}
    </article>`;
}
```

- [ ] **Step 4: 运行测试，验证通过**

```bash
pytest tests/test_console_js_timeline.py -v
```

Expected: 4 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/advanced_trading_agent/web/static/timeline.js tests/test_console_js_timeline.py
git commit -m "feat(web): extract timeline.js — role nodes, round dividers, VERDICT, callouts"
```

---

### Task 6: 创建 popover.js 模块（数据采集 popover）

**Files:**
- Create: `src/advanced_trading_agent/web/static/popover.js`
- Create: `tests/test_console_js_popover.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_console_js_popover.py
import json, subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
POP = REPO / "src/advanced_trading_agent/web/static/popover.js"

def _extract(name):
    text = POP.read_text(encoding="utf-8")
    start = text.find(f"export function {name}")
    assert start != -1
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{": depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0: return text[start:i+1]
    raise AssertionError

def _run(js):
    return subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)

def test_render_progress_step_done():
    js = f"""
    const {{ renderProgressStep }} = eval({json.dumps(_extract('renderProgressStep'))});
    const html = renderProgressStep({{ idx: 1, label: '解析交易日', status: 'done', stat: '08-06' }});
    if (!html.includes('done')) process.exit(1);
    if (!html.includes('解析交易日')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_render_progress_step_active():
    js = f"""
    const {{ renderProgressStep }} = eval({json.dumps(_extract('renderProgressStep'))});
    const html = renderProgressStep({{ idx: 4, label: '逐票采集', status: 'active', stat: '3 / 8' }});
    if (!html.includes('active')) process.exit(1);
    if (!html.includes('逐票采集')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_render_failure_pill():
    js = f"""
    const {{ renderFailurePill }} = eval({json.dumps(_extract('renderFailurePill'))});
    const html = renderFailurePill('akshare', '新闻限流', '已切换');
    if (!html.includes('akshare')) process.exit(1);
    if (!html.includes('新闻限流')) process.exit(1);
    if (!html.includes('已切换')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
```

- [ ] **Step 2: 运行测试，验证失败**

```bash
pytest tests/test_console_js_popover.py -v
```

Expected: 3 tests FAIL

- [ ] **Step 3: 实现 popover.js**

```javascript
// src/advanced_trading_agent/web/static/popover.js
// Data-collection popover — 5-step progress + failure pills.

const STEP_LABELS = [
  '解析交易日', 'Top 板块', 'ETF 池', '逐票采集', '完成',
];

export function renderProgressStep({ idx, label, status, stat }) {
  const checkOrNum = status === 'done'
    ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px"><polyline points="20 6 9 17 4 12"/></svg>`
    : String(idx);
  const statHtml = stat ? `<span class="stat">${stat}</span>` : '';
  return `
    <div class="step ${status || ''}">
      <span class="num">${checkOrNum}</span>
      <span class="label">${label || STEP_LABELS[idx - 1] || ''}</span>
      ${statHtml}
    </div>`;
}

export function renderFailurePill(vendor, message, fallback) {
  return `<span class="pill"><span class="dot"></span>${vendor} · ${message}${fallback ? ' → ' + fallback : ''}</span>`;
}

export function renderPopover({ date, topN, steps = [], failures = [], state = 'ready' }) {
  const stepsHtml = steps.map(s => renderProgressStep(s)).join('');
  const failsHtml = failures.map(f => renderFailurePill(f.vendor, f.message, f.fallback)).join('');
  const badge = state === 'ready' ? 'ready' : state === 'degraded' ? 'degraded' : 'insufficient';
  return `
    <div class="popover" role="dialog" aria-label="数据准备">
      <div class="pop-head">
        <div class="pop-title">
          <span class="icon-wrap">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="20" x2="20" y2="20"/><rect x="6" y="13" width="3" height="7"/><rect x="11" y="9" width="3" height="11"/><rect x="16" y="5" width="3" height="15"/></svg>
          </span>
          数据准备
          <span class="badge">${badge}</span>
        </div>
        <button class="pop-close" aria-label="关闭">×</button>
      </div>
      <div class="pop-form">
        <div class="pop-field"><label>交易日</label><input class="pop-input" type="text" value="${date || ''}" readonly /></div>
        <div class="pop-field"><label>Top N 候选</label><input class="pop-input" type="text" value="${topN || 10}" /></div>
      </div>
      <div class="pop-actions">
        <button class="pop-btn primary">↻ 重新采集</button>
        <button class="pop-btn ghost">⤓ 导出</button>
      </div>
      <div class="pop-section-title">采集进度 <span class="elapsed">⏱ ${steps.length - 1}/5</span></div>
      <div class="progress">${stepsHtml}</div>
      ${failsHtml ? `
        <div class="pop-section-title">失败 / 降级 <span class="elapsed">${failures.length} 项</span></div>
        <div class="failures">${failsHtml}</div>
      ` : ''}
    </div>`;
}

export function togglePopover() {
  const pop = document.getElementById('dataPopover');
  if (!pop) return false;
  const open = pop.classList.toggle('is-open');
  return open;
}

export function initPopover() {
  const trigger = document.getElementById('dataPill');
  const closeBtn = document.querySelector('#dataPopover .pop-close');
  if (trigger) trigger.addEventListener('click', togglePopover);
  if (closeBtn) closeBtn.addEventListener('click', () => {
    const pop = document.getElementById('dataPopover');
    if (pop) pop.classList.remove('is-open');
  });
}
```

- [ ] **Step 4: 运行测试，验证通过**

```bash
pytest tests/test_console_js_popover.py -v
```

Expected: 3 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/advanced_trading_agent/web/static/popover.js tests/test_console_js_popover.py
git commit -m "feat(web): extract popover.js — data-collection progress + failure pills"
```

---

### Task 7: 创建 drawer.js 模块（右侧抽屉）

**Files:**
- Create: `src/advanced_trading_agent/web/static/drawer.js`
- Create: `tests/test_console_js_drawer.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_console_js_drawer.py
import json, subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DR = REPO / "src/advanced_trading_agent/web/static/drawer.js"

def _extract(name):
    text = DR.read_text(encoding="utf-8")
    start = text.find(f"export function {name}")
    assert start != -1
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{": depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0: return text[start:i+1]
    raise AssertionError

def _run(js):
    return subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)

def test_render_provider_chip_active():
    js = f"""
    const {{ renderProviderChip }} = eval({json.dumps(_extract('renderProviderChip'))});
    const html = renderProviderChip({{ id: 'minimax', name: 'MiniMax', meta: 'Text-01', active: true }});
    if (!html.includes('MiniMax')) process.exit(1);
    if (!html.includes('active')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_render_provider_chip_inactive():
    js = f"""
    const {{ renderProviderChip }} = eval({json.dumps(_extract('renderProviderChip'))});
    const html = renderProviderChip({{ id: 'openai', name: 'OpenAI', meta: 'GPT-4o' }});
    if (!html.includes('OpenAI')) process.exit(1);
    if (html.includes('active')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"

def test_render_api_key_section():
    js = f"""
    const {{ renderApiKeySection }} = eval({json.dumps(_extract('renderApiKeySection'))});
    const html = renderApiKeySection({{
        providers: [
            {{ id: 'minimax', name: 'MiniMax', meta: 'Text-01', active: true }},
            {{ id: 'openai', name: 'OpenAI', meta: 'GPT-4o' }},
        ],
        apiKey: 'eyJh***',
        baseUrl: 'https://api.minimax.chat/v1',
    }});
    if (!html.includes('PROVIDER 选择')) process.exit(1);
    if (!html.includes('测试连接')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
```

- [ ] **Step 2: 运行测试，验证失败**

```bash
pytest tests/test_console_js_drawer.py -v
```

Expected: 3 tests FAIL

- [ ] **Step 3: 实现 drawer.js**

```javascript
// src/advanced_trading_agent/web/static/drawer.js
// Right-side drawer — only 2 tabs: LLM API Key + 数据采集.

const PROVIDERS = [
  { id: 'minimax',   name: 'MiniMax',   meta: 'Text-01', bg: 'linear-gradient(135deg,#ff6b35,#f7931e)' },
  { id: 'openai',    name: 'OpenAI',    meta: 'GPT-4o',  bg: '#10a37f' },
  { id: 'anthropic', name: 'Anthropic', meta: 'Claude',  bg: '#d97757' },
  { id: 'deepseek',  name: 'DeepSeek',  meta: 'R1',      bg: '#4d6bfe' },
];

export function renderProviderChip({ id, name, meta, active }) {
  const p = PROVIDERS.find(x => x.id === id) || { bg: '#9c8e7c' };
  const cls = active ? 'provider-chip active' : 'provider-chip';
  return `
    <div class="${cls}" data-provider="${id}">
      <span class="logo" style="background:${p.bg}">${name[0]}</span>
      <span>${name}</span>
      <span class="meta">${meta || ''}</span>
      ${active ? '<span class="check">✓</span>' : ''}
    </div>`;
}

export function renderApiKeySection({ providers = [], apiKey, baseUrl }) {
  const chipsHtml = providers.map(p => renderProviderChip(p)).join('');
  return `
    <div class="card">
      <div class="card-title">
        <span>PROVIDER 选择</span>
        <span class="status-ok">已激活</span>
      </div>
      <div class="provider-grid">${chipsHtml}</div>
    </div>
    <div class="card">
      <div class="card-title">API Key</div>
      <div class="field-icon-wrap" style="margin-bottom:10px">
        <span class="field-icon">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3M15 8l3 3"/></svg>
        </span>
        <input class="field-input with-icon" type="password" value="${apiKey || ''}" readonly />
      </div>
      <div class="field-row" style="margin-bottom:12px">
        <input class="field-input" value="${baseUrl || ''}" readonly />
        <button style="flex:0 0 auto;padding:9px 12px;border-radius:8px;background:var(--bg-3);color:var(--ink-1);border:1px solid var(--line);font-size:13px;font-weight:500;cursor:pointer">编辑</button>
      </div>
      <button class="test-btn">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>
        测试连接 & 验证余额
      </button>
    </div>`;
}

export function openDrawer() {
  const d = document.getElementById('drawer');
  const scrim = document.getElementById('drawerScrim');
  if (d) d.classList.add('is-open');
  if (scrim) scrim.classList.add('is-open');
}

export function closeDrawer() {
  const d = document.getElementById('drawer');
  const scrim = document.getElementById('drawerScrim');
  if (d) d.classList.remove('is-open');
  if (scrim) scrim.classList.remove('is-open');
}

export function initDrawer(onTabSwitch) {
  const toggle = document.getElementById('drawerToggle');
  const close = document.getElementById('drawerClose');
  const scrim = document.getElementById('drawerScrim');
  if (toggle) toggle.addEventListener('click', openDrawer);
  if (close) close.addEventListener('click', closeDrawer);
  if (scrim) scrim.addEventListener('click', closeDrawer);
  document.querySelectorAll('.drawer-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      const target = tab.dataset.tab;
      document.querySelectorAll('.drawer-tab').forEach(t => t.classList.toggle('is-active', t === tab));
      document.querySelectorAll('.drawer-pane').forEach(p => p.classList.toggle('is-active', p.dataset.pane === target));
      if (onTabSwitch) onTabSwitch(target);
    });
  });
}
```

- [ ] **Step 4: 运行测试，验证通过**

```bash
pytest tests/test_console_js_drawer.py -v
```

Expected: 3 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/advanced_trading_agent/web/static/drawer.js tests/test_console_js_drawer.py
git commit -m "feat(web): extract drawer.js — 2-tab drawer (LLM Key + 数据采集)"
```

---

## Phase 2: base.html + app.css 重构

### Task 8: 重写 base.html 为 chat-first 单视图

**Files:**
- Modify: `src/advanced_trading_agent/web/templates/base.html`

- [ ] **Step 1: 删除 5 tab 导航**

```html
<!-- 删除: 旧的 5 tab nav (`.tab-link` 系列) -->
```

Remove all `<a class="tab-link" data-tab-link="...">` elements and the `<nav>` containing them.

- [ ] **Step 2: 添加新顶栏**

```html
<header class="topbar">
  <button class="icon-btn" id="drawerToggle" aria-label="抽屉菜单">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18M3 12h18M3 18h18"/></svg>
  </button>
  <div class="brand"><span class="brand-mark">钱</span> 钱盾 · 圆桌</div>
  <div class="topbar-meta">
    <span><span class="dot"></span>实时 · SSE 已连接</span>
    <span class="data-pill" id="dataPill"><span class="dot"></span>数据 · <span id="dataDate">2026-08-06</span></span>
    <button class="icon-btn" aria-label="切换暗色">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32l1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32l1.41-1.41"/></svg>
    </button>
  </div>
</header>
```

- [ ] **Step 3: 添加主聊天区**

```html
<main class="chat" id="chatScroll">
  <!-- 初始空状态由 mockup-1 填充 -->
  <!-- 用户/助手消息动态插入 -->
</main>
```

- [ ] **Step 4: 添加底部输入区**

```html
<div class="composer">
  <div class="composer-inner">
    <textarea id="composerTextarea" placeholder="问我任何 A 股板块 / ETF 问题…" rows="1"></textarea>
    <div class="composer-tools">
      <button class="tool-btn" title="附件"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/></svg></button>
      <button class="tool-btn" title="语音"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v4M8 23h8"/></svg></button>
    </div>
    <button class="send-btn" id="composerSend" title="发送"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M5 12l14 0M13 5l7 7-7 7"/></svg></button>
  </div>
  <div class="composer-foot">钱盾 · v6.6 · 研究辅助，不构成交易建议</div>
</div>
```

- [ ] **Step 5: 添加抽屉 + 遮罩**

```html
<div id="drawerScrim" class="scrim" hidden></div>
<aside id="drawer" class="drawer" aria-hidden="true">
  <header class="drawer-head">
    <div class="drawer-title">
      <span class="icon-wrap">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
      </span>
      控制台
    </div>
    <button id="drawerClose" class="drawer-close" aria-label="关闭 (Esc)">×</button>
  </header>
  <nav class="drawer-tabs">
    <div class="drawer-tab is-active" data-tab="llm">
      <span class="ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="15" r="4"/><path d="M10.85 12.15L19 4M18 5l3 3M15 8l3 3"/></svg></span>
      LLM API Key
    </div>
    <div class="drawer-tab" data-tab="data">
      <span class="ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="20" x2="20" y2="20"/><rect x="6" y="13" width="3" height="7"/><rect x="11" y="9" width="3" height="11"/><rect x="16" y="5" width="3" height="15"/></svg></span>
      数据采集
    </div>
  </nav>
  <div class="drawer-body">
    <div class="drawer-pane is-active" data-pane="llm" id="llmPane"></div>
    <div class="drawer-pane" data-pane="data" id="dataPane"></div>
  </div>
</aside>
```

- [ ] **Step 6: 添加数据 popover 容器**

```html
<div id="dataPopover" class="popover-wrap" hidden></div>
```

- [ ] **Step 7: 引入 6 个新模块（替换原 console.js）**

```html
<script type="module" src="/static/utils.js"></script>
<script type="module" src="/static/sse.js"></script>
<script type="module" src="/static/chat.js"></script>
<script type="module" src="/static/timeline.js"></script>
<script type="module" src="/static/popover.js"></script>
<script type="module" src="/static/drawer.js"></script>
```

- [ ] **Step 8: Commit**

```bash
git add src/advanced_trading_agent/web/templates/base.html
git commit -m "feat(web): rewrite base.html — chat-first single view + drawer + popover"
```

---

### Task 9: 在 app.css 添加 chat-first 样式

**Files:**
- Modify: `src/advanced_trading_agent/web/static/app.css`

- [ ] **Step 1: 添加顶栏玻璃磨砂样式**

```css
/* === 顶栏 (玻璃磨砂) === */
.topbar {
  height: 56px; display: flex; align-items: center; gap: 12px;
  padding: 0 20px;
  background: rgba(251, 248, 241, 0.72);
  backdrop-filter: blur(20px) saturate(180%);
  -webkit-backdrop-filter: blur(20px) saturate(180%);
  border-bottom: 1px solid var(--line);
  position: sticky; top: 0; z-index: 100;
}
.icon-btn {
  width: 34px; height: 34px; display: inline-flex; align-items: center; justify-content: center;
  background: transparent; border: 1px solid transparent; border-radius: 8px;
  color: var(--ink-2); cursor: pointer; transition: all 0.15s ease;
}
.icon-btn:hover { background: var(--bg-3); color: var(--ink-0); transform: translateY(-1px); }
.icon-btn svg { width: 18px; height: 18px; }
.brand {
  display: flex; align-items: center; gap: 10px;
  font-weight: 600; font-size: 15px; color: var(--ink-0);
}
.brand-mark {
  width: 28px; height: 28px; border-radius: 7px;
  background: linear-gradient(135deg, var(--brand) 0%, var(--brand-bright) 100%);
  display: inline-flex; align-items: center; justify-content: center;
  color: #faf6ed; font-size: 14px; font-weight: 700;
  box-shadow: 0 2px 8px var(--brand-glow), inset 0 1px 0 rgba(255,255,255,0.25);
}
.topbar-meta { display: flex; align-items: center; gap: 14px; margin-left: auto; color: var(--ink-2); font-size: 12px; }
.data-pill {
  display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px;
  background: rgba(255,255,255,0.7); border: 1px solid var(--line); border-radius: 999px;
  color: var(--ink-1); font-size: 12px; font-weight: 500; cursor: pointer;
}
.data-pill .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--green); box-shadow: 0 0 8px rgba(79,117,88,0.6); }
```

- [ ] **Step 2: 添加聊天区 + 消息气泡样式**

```css
/* === 聊天区 === */
.chat {
  flex: 1; overflow-y: auto; padding: 24px 24px 16px;
  display: flex; flex-direction: column; gap: 16px;
}
.msg { display: flex; gap: 12px; align-items: flex-start; }
.msg.user { flex-direction: row-reverse; }
.avatar {
  width: 34px; height: 34px; border-radius: 50%; flex-shrink: 0;
  display: inline-flex; align-items: center; justify-content: center;
  font-size: 13px; font-weight: 600;
}
.avatar.user {
  background: linear-gradient(135deg, var(--brand) 0%, var(--brand-bright) 100%);
  color: #faf6ed; box-shadow: 0 2px 8px var(--brand-glow), inset 0 1px 0 rgba(255,255,255,0.25);
}
.avatar.bot {
  background: var(--bg-3); color: var(--ink-1); border: 1px solid var(--line-strong);
}
.bubble {
  padding: 11px 16px; border-radius: 14px; max-width: 560px;
  font-size: 14px; line-height: 1.6;
  box-shadow: var(--shadow); position: relative;
}
.msg.user .bubble {
  background: linear-gradient(135deg, var(--brand) 0%, var(--brand-bright) 100%);
  color: #faf6ed; border-bottom-right-radius: 3px;
  box-shadow: 0 4px 12px var(--brand-glow);
}
.msg.bot .bubble {
  background: rgba(255,255,255,0.85); backdrop-filter: blur(12px);
  border: 1px solid var(--line); border-bottom-left-radius: 3px;
}
```

- [ ] **Step 3: 添加时间轴 + VERDICT 样式**

```css
/* === 深度思考时间轴 === */
.timeline-wrap {
  background: rgba(255,255,255,0.85); backdrop-filter: blur(20px) saturate(180%);
  border: 1px solid var(--line); border-radius: 16px; padding: 14px 14px 16px;
  box-shadow: var(--shadow); margin: 10px 0;
}
.timeline { position: relative; padding: 2px 0 2px 22px; border-left: 1.5px dashed var(--line-strong); margin-left: 6px; }
.tl-item {
  position: relative; padding: 9px 12px 10px 14px; margin-bottom: 6px;
  background: rgba(255,255,255,0.7); border: 1px solid var(--line); border-radius: 10px;
  display: flex; flex-direction: column; gap: 4px;
  border-left: 3px solid var(--line-strong); transition: all 0.15s ease;
}
.tl-item.market { border-left-color: var(--blue); }
.tl-item.event { border-left-color: var(--violet); }
.tl-item.analysis { border-left-color: var(--green); }
.tl-item.risk { border-left-color: var(--red); }
.tl-item.moderator-q { border-left-color: var(--amber); background: rgba(180,129,66,0.04); }
.tl-item::before {
  content: ''; position: absolute; left: -25px; top: 14px; width: 10px; height: 10px;
  border-radius: 50%; background: var(--bg-3); border: 2px solid var(--bg-0);
}
.tl-item.market::before { background: var(--blue); border-color: var(--blue); box-shadow: 0 0 0 3px rgba(90,122,138,0.10); }
/* ... (other role colors) */
.round-divider {
  display: flex; align-items: center; gap: 10px; margin: 6px 0 10px;
  font-size: 11px; font-weight: 700; color: var(--ink-2); text-transform: uppercase; letter-spacing: 1.2px;
}
.round-divider::before, .round-divider::after {
  content: ''; flex: 1; height: 1px;
  background: linear-gradient(90deg, transparent, var(--line-strong), transparent);
}

/* === VERDICT 高潮卡 === */
.verdict-card {
  background: linear-gradient(135deg, rgba(79,117,88,0.10), rgba(79,117,88,0.04));
  border: 1.5px solid rgba(79,117,88,0.40); border-radius: 16px;
  padding: 16px 18px 18px; box-shadow: 0 12px 32px -8px rgba(79,117,88,0.35);
  position: relative; overflow: hidden;
}
.badge-large {
  display: inline-flex; align-items: center; gap: 8px; padding: 7px 16px;
  background: linear-gradient(135deg, var(--green) 0%, #6a9472 100%);
  color: #fff; border-radius: 10px; font-size: 14px; font-weight: 700; letter-spacing: 0.5px;
  box-shadow: 0 4px 12px rgba(79,117,88,0.40);
}
.vote-bars { display: flex; gap: 3px; height: 18px; align-items: stretch; border-radius: 6px; overflow: hidden; border: 1px solid var(--line); }
.vote-bar { display: flex; align-items: center; justify-content: center; font-size: 10px; font-weight: 700; color: #fff; }
.vote-bar.recommend { background: linear-gradient(180deg, var(--green), #3d5d46); }
.vote-bar.watch { background: linear-gradient(180deg, var(--amber), #8e6633); }
.vote-bar.neutral { background: linear-gradient(180deg, var(--ink-3), #5a5448); }
.verdict-row { display: flex; align-items: center; gap: 14px; margin-bottom: 12px; }
.verdict-row .gauge { flex: 1; height: 8px; background: var(--bg-3); border-radius: 4px; overflow: hidden; position: relative; }
.verdict-row .gauge .fill { position: absolute; top: 0; left: 0; height: 100%; background: linear-gradient(90deg, var(--green), #6a9472); border-radius: 4px; }
```

- [ ] **Step 4: 添加抽屉样式**

```css
/* === 抽屉 === */
.scrim { position: fixed; inset: 0; background: rgba(31,24,18,0.18); z-index: 200; opacity: 0; transition: opacity 0.2s ease; }
.scrim.is-open { opacity: 1; }
.drawer {
  position: fixed; top: 0; right: 0; bottom: 0; width: 440px;
  background: rgba(251,248,241,0.92); backdrop-filter: blur(24px) saturate(180%);
  border-left: 1px solid var(--line-strong);
  box-shadow: var(--shadow-lg); z-index: 201;
  transform: translateX(100%); transition: transform 0.25s ease;
  display: flex; flex-direction: column;
}
.drawer.is-open { transform: translateX(0); }
.drawer-tabs { display: flex; gap: 0; padding: 0 12px; border-bottom: 1px solid var(--line); }
.drawer-tab {
  padding: 10px 14px; font-size: 13px; color: var(--ink-2); cursor: pointer;
  border-bottom: 2px solid transparent; font-weight: 500;
  display: inline-flex; align-items: center; gap: 6px;
}
.drawer-tab.is-active { color: var(--brand); border-bottom-color: var(--brand); font-weight: 600; }
.drawer-pane { display: none; padding: 18px 20px; flex-direction: column; gap: 14px; overflow-y: auto; flex: 1; }
.drawer-pane.is-active { display: flex; }
```

- [ ] **Step 5: 添加 popover 样式**

```css
/* === 数据 popover === */
.popover-wrap {
  position: fixed; top: 64px; right: 80px; z-index: 150;
}
.popover-wrap[hidden] { display: none; }
.popover {
  width: 380px; background: rgba(255,255,255,0.88);
  backdrop-filter: blur(24px) saturate(180%);
  border: 1px solid var(--line-strong); border-radius: 16px;
  box-shadow: var(--shadow-lg); padding: 16px;
}
.pop-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px; }
.pop-title { font-weight: 600; font-size: 14.5px; color: var(--ink-0); display: flex; align-items: center; gap: 8px; }
.pop-title .badge {
  font-size: 10px; padding: 2px 8px; border-radius: 999px;
  background: var(--green-soft); color: var(--green); font-weight: 600;
  border: 1px solid rgba(79,117,88,0.3);
}
.pop-close { width: 24px; height: 24px; border: 0; background: transparent; color: var(--ink-3); cursor: pointer; font-size: 18px; }
.pop-form { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 12px; }
.pop-field label { display: block; font-size: 10.5px; color: var(--ink-2); margin-bottom: 4px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; }
.pop-input {
  width: 100%; padding: 8px 10px; background: var(--bg-1);
  border: 1px solid var(--line); border-radius: 8px; font-size: 13px; color: var(--ink-0);
}
.pop-input:focus { outline: none; border-color: var(--brand); box-shadow: 0 0 0 3px var(--brand-soft); }
.progress { display: flex; flex-direction: column; gap: 4px; margin-bottom: 12px; }
.step { display: flex; align-items: center; gap: 10px; padding: 6px 8px; font-size: 12.5px; border-radius: 8px; }
.step .num { width: 22px; height: 22px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center;
  font-size: 10px; font-weight: 700; background: var(--bg-3); color: var(--ink-2); border: 1px solid var(--line); flex-shrink: 0; }
.step.done .num { background: linear-gradient(135deg, var(--green) 0%, #6a9472 100%); color: #fff; border-color: var(--green); }
.step.active .num { background: linear-gradient(135deg, var(--brand) 0%, var(--brand-bright) 100%); color: #fff; border-color: var(--brand); }
```

- [ ] **Step 6: Commit**

```bash
git add src/advanced_trading_agent/web/static/app.css
git commit -m "feat(web): add chat-first styles — topbar, chat, timeline, verdict, drawer, popover"
```

---

## Phase 3: console.js 整合层

### Task 10: 写 main.js 入口整合所有模块

**Files:**
- Create: `src/advanced_trading_agent/web/static/main.js`

- [ ] **Step 1: 创建 main.js 整合层**

```javascript
// src/advanced_trading_agent/web/static/main.js
// Entry point — orchestrates chat / timeline / popover / drawer modules.

import { connectSSE } from './sse.js';
import { appendUserMessage, appendAssistantPlaceholder, initComposer, scrollToBottom } from './chat.js';
import { renderRoleNode, renderRoundDivider, renderModeratorQuestion, renderVerdictCard, renderFinalReply } from './timeline.js';
import { renderPopover, initPopover } from './popover.js';
import { renderApiKeySection, initDrawer } from './drawer.js';

const CONV_ENDPOINT = '/api/v1/roundtable/run';
const SSE_ENDPOINT = '/api/v1/roundtable/stream';

let currentConvId = null;

async function sendMessage(text) {
  appendUserMessage(text);
  const placeholderId = `conv-${Date.now()}`;
  appendAssistantPlaceholder(placeholderId);
  currentConvId = placeholderId;

  try {
    const resp = await fetch(CONV_ENDPOINT, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: text, conversation_id: currentConvId }),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const json = await resp.json();
    currentConvId = json.conversation_id || currentConvId;
    subscribeToSSE();
  } catch (e) {
    replacePlaceholder(currentConvId, `<div class="bubble">错误：${e.message}</div>`);
  }
}

function subscribeToSSE() {
  return connectSSE(`${SSE_ENDPOINT}?conversation_id=${currentConvId}`, onSSEEvent);
}

function onSSEEvent(ev) {
  const container = document.querySelector(`[data-conversation-id="${currentConvId}"]`);
  if (!container) return;

  switch (ev.type) {
    case 'conversation_started':
      // Initial header
      container.insertAdjacentHTML('beforeend', renderThinkHeader(ev));
      break;
    case 'agent_evidence':
      container.insertAdjacentHTML('beforeend', renderRoleNode(ev));
      scrollToBottom();
      break;
    case 'moderator_question':
      container.insertAdjacentHTML('beforeend', renderModeratorQuestion(ev.text, ev.timestamp));
      scrollToBottom();
      break;
    case 'round_divider':
      container.insertAdjacentHTML('beforeend', renderRoundDivider(ev.round));
      scrollToBottom();
      break;
    case 'verdict':
      container.insertAdjacentHTML('beforeend', renderVerdictCard(ev));
      scrollToBottom();
      break;
    case 'final_reply':
      container.insertAdjacentHTML('beforeend', renderFinalReply(ev));
      scrollToBottom();
      removePlaceholder();
      break;
    case 'error':
      container.insertAdjacentHTML('beforeend', `<div class="callout warn">⚠ ${ev.message || 'Unknown error'}</div>`);
      scrollToBottom();
      removePlaceholder();
      break;
  }
}

function renderThinkHeader(ev) {
  return `
    <article class="think-card">
      <header class="think-head">
        <span class="brain"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="6" r="1.5"/><circle cx="9" cy="12" r="1.5"/><circle cx="15" cy="12" r="1.5"/><circle cx="12" cy="18" r="1.5"/><path d="M12 7.5v3M10.5 13.5l1.5 3M13.5 13.5l-1.5 3"/></svg></span>
        <h3>深度思考 · 圆桌会议</h3>
        <span class="status">进行中</span>
      </header>
      <div class="vote-bar">${(ev.agents || []).map(renderVoteChip).join('')}</div>
    </article>`;
}

function renderVoteChip({ role, stance }) {
  return `<span class="vote-chip" data-role="${role}"><span class="role-dot">${role[0].toUpperCase()}</span>${role}<span class="stance-mark ${(stance || 'neutral').toLowerCase()}">●</span></span>`;
}

function removePlaceholder() {
  document.querySelectorAll('.bubble.placeholder').forEach(el => el.remove());
}

function replacePlaceholder(id, html) {
  const el = document.querySelector(`[data-conversation-id="${id}"] .bubble.placeholder`);
  if (el) el.outerHTML = html;
}

function loadDrawerContent() {
  // Fetch LLM config and render
  fetch('/api/v1/system/llm-config').then(r => r.json()).then(cfg => {
    document.getElementById('llmPane').innerHTML = renderApiKeySection({
      providers: cfg.providers || [],
      apiKey: cfg.api_key_masked || '',
      baseUrl: cfg.base_url || '',
    });
  }).catch(() => {
    document.getElementById('llmPane').innerHTML = '<div class="card">无法加载 LLM 配置</div>';
  });

  // Fetch data collection status
  fetch('/api/v1/data/health').then(r => r.json()).then(status => {
    document.getElementById('dataPane').innerHTML = renderPopover({
      date: status.date,
      topN: status.top_n,
      steps: status.steps || [],
      failures: status.failures || [],
      state: status.state,
    });
  }).catch(() => {
    document.getElementById('dataPane').innerHTML = '<div class="card">无法加载数据状态</div>';
  });
}

document.addEventListener('DOMContentLoaded', () => {
  initComposer(sendMessage);
  initDrawer(loadDrawerContent);
  initPopover();
});
```

- [ ] **Step 2: 删除原 console.js（或重命名为 console.legacy.js）**

```bash
mv src/advanced_trading_agent/web/static/console.js src/advanced_trading_agent/web/static/console.legacy.js
```

- [ ] **Step 3: 更新 base.html 引用**

```html
<script type="module" src="/static/main.js"></script>
```

替换原 `<script src="/static/console.js"></script>`。

- [ ] **Step 4: 启动 web 并访问，确认所有模块加载**

```bash
python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766
# 在另一个终端:
curl -sf http://127.0.0.1:8766/healthz
curl -sf http://127.0.0.1:8766/ | grep -E "(chatScroll|composerTextarea|dataPopover)"
```

Expected: 200 OK, all new element IDs present.

- [ ] **Step 5: Commit**

```bash
git add src/advanced_trading_agent/web/static/main.js src/advanced_trading_agent/web/static/console.legacy.js src/advanced_trading_agent/web/templates/base.html
git commit -m "feat(web): integrate 6 modules via main.js — chat-first flow wired end-to-end"
```

---

## Phase 4: 前后端契约审计

### Task 11: 写契约审计脚本

**Files:**
- Create: `scripts/audit_frontend_backend_contract.py`

- [ ] **Step 1: 创建扫描脚本**

```python
#!/usr/bin/env python3
"""Audit frontend↔backend contract: scan JS fetch calls and compare to Python Pydantic models."""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
JS_DIR = REPO / "src/advanced_trading_agent/web/static"
PY_DIR = REPO / "src/advanced_trading_agent/web"

# Extract all fetch URLs from JS
fetch_pattern = re.compile(r"""fetch\(['"]([^'"]+)['"]""")
js_files = list(JS_DIR.glob("*.js"))
endpoints_called = set()
for f in js_files:
    text = f.read_text(encoding="utf-8")
    endpoints_called.update(fetch_pattern.findall(text))

# Extract all @app.get / @app.post from Python
route_pattern = re.compile(r"@app\.(?:get|post|put|delete|patch)\(['\"]([^'\"]+)['\"]")
py_file = PY_DIR / "console.py"
text = py_file.read_text(encoding="utf-8")
endpoints_defined = set(route_pattern.findall(text))

# Diff
called_paths = {e.split('?')[0] for e in endpoints_called}
defined_paths = set(endpoints_defined)

missing_in_backend = called_paths - defined_paths
unused_in_frontend = defined_paths - called_paths

print("=== Audit Report ===")
print(f"JS files scanned: {len(js_files)}")
print(f"Endpoints called from JS: {len(endpoints_called)}")
print(f"Endpoints defined in Python: {len(defined_paths)}")
print()
print("Missing in backend (JS calls but no Python route):")
for e in sorted(missing_in_backend): print(f"  ❌ {e}")
print()
print("Unused in frontend (Python defines but JS doesn't call):")
for e in sorted(unused_in_frontend): print(f"  ⚠  {e}")
```

- [ ] **Step 2: 运行审计**

```bash
python scripts/audit_frontend_backend_contract.py | tee /tmp/contract-audit.txt
```

- [ ] **Step 3: 生成契约差异文档**

```bash
python -c "
content = open('/tmp/contract-audit.txt').read()
md = '''# Frontend ↔ Backend Contract Audit · 2026-08-06

> 自动生成 by `scripts/audit_frontend_backend_contract.py`

\`\`\`
''' + content + '''\`\`\`

## 修复清单

根据上面输出：

### Missing in backend
'''
open('docs/research/frontend-backend-contract-2026-08-06.md', 'w').write(md)
"
```

- [ ] **Step 4: 手动修复缺失端点（见 console.py）**

对每个 missing endpoint，要么：
- 在 `console.py` 添加对应 `@app.get/post` 路由
- 或删除 JS 端的 `fetch()` 调用

- [ ] **Step 5: Commit**

```bash
git add scripts/audit_frontend_backend_contract.py docs/research/frontend-backend-contract-2026-08-06.md
git commit -m "feat(tools): frontend-backend contract audit script + initial diff doc"
```

---

### Task 12: 写契约快照测试

**Files:**
- Create: `tests/test_frontend_backend_contract.py`

- [ ] **Step 1: 写快照测试**

```python
"""Snapshot tests for /api/v1/* response shapes."""
import json
import pytest
from fastapi.testclient import TestClient
from advanced_trading_agent.web.console import app

client = TestClient(app)

def test_healthz():
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}

def test_readyz():
    r = client.get("/readyz")
    assert r.status_code in (200, 503)
    body = r.json()
    assert "status" in body

def test_system_status():
    r = client.get("/api/v1/system/status")
    assert r.status_code == 200
    body = r.json()
    assert "data" in body
    # snapshot key fields
    assert isinstance(body["data"].get("version"), str)

def test_roundtable_run_accepts_minimal():
    r = client.post("/api/v1/roundtable/run", json={"message": "test query"})
    assert r.status_code in (200, 202)
    body = r.json()
    assert "conversation_id" in body or "ok" in body

def test_data_health():
    r = client.get("/api/v1/data/health")
    assert r.status_code == 200
    body = r.json()
    assert "data" in body
    assert "state" in body["data"]  # ready / degraded / insufficient

def test_data_cache_refresh_idempotent():
    r1 = client.post("/api/v1/data/cache/refresh", json={"date": "2026-08-06"})
    r2 = client.post("/api/v1/data/cache/refresh", json={"date": "2026-08-06"})
    assert r1.status_code in (200, 202)
    assert r2.status_code in (200, 202)

def test_portfolio_account_shape():
    r = client.get("/api/v1/portfolio/account")
    if r.status_code == 200:
        body = r.json()
        assert "data" in body

def test_portfolio_positions_shape():
    r = client.get("/api/v1/portfolio/positions")
    if r.status_code == 200:
        body = r.json()
        assert "data" in body

def test_risk_current_shape():
    r = client.get("/api/v1/risk/current")
    if r.status_code == 200:
        body = r.json()
        assert "data" in body

def test_memory_conversations_shape():
    r = client.get("/api/v1/memory/conversations")
    if r.status_code == 200:
        body = r.json()
        assert "data" in body
```

- [ ] **Step 2: 运行测试**

```bash
pytest tests/test_frontend_backend_contract.py -v
```

- [ ] **Step 3: 修复任何失败的端点（按测试输出）**

对每个 FAIL 的端点，要么：
- 修复后端响应使其符合前端预期
- 或修复前端使其匹配后端
- 或更新测试以反映实际契约

- [ ] **Step 4: Commit**

```bash
git add tests/test_frontend_backend_contract.py
git commit -m "test(web): add frontend-backend contract snapshot tests for all /api/v1/* endpoints"
```

---

## Phase 5: 验证

### Task 13: 静态截图回归

**Files:**
- Use: `docs/superpowers/specs/2026-08-06-ui-redesign-mockups/render.py` (已存在)

- [ ] **Step 1: 渲染所有 mockup**

```bash
"C:/Users/Administrator/miniconda3/python.exe" \
  "C:/Users/Administrator/Desktop/trading agent/advanced_trading_agent/docs/superpowers/specs/2026-08-06-ui-redesign-mockups/render.py"
```

Expected: 5 PNG files (mockup-0 through mockup-4)

- [ ] **Step 2: 视觉对比**

打开 5 个 PNG 文件，逐个确认：
- mockup-1 (empty): welcome screen with 4 suggestion cards
- mockup-2 (roundtable): deep thinking timeline + VERDICT + final reply callouts
- mockup-3 (popover): data prep card with 5-step progress
- mockup-4 (drawer): right drawer with LLM Key provider chips

- [ ] **Step 3: 对比 mockup 和实际 web 渲染**

```bash
"C:/Users/Administrator/miniconda3/python.exe" -c "
from playwright.sync_api import sync_playwright
from pathlib import Path

HERE = Path('C:/Users/Administrator/Desktop/trading agent/advanced_trading_agent')
CHROMIUM = r'C:\Users\Administrator\AppData\Local\ms-playwright\chromium-1223\chrome-win64\chrome.exe'

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROMIUM)
    page = browser.new_page(viewport={'width':1280,'height':800}, device_scale_factor=2)
    page.goto(f'file://{HERE}/src/advanced_trading_agent/web/templates/base.html', wait_until='networkidle')
    page.wait_for_timeout(1000)
    page.screenshot(path=str(HERE/'web-actual-empty.png'), full_page=False)
    browser.close()
print('done')
"
```

- [ ] **Step 4: 记录回归结果**

在 `docs/issues/2026-08-ui-redesign-regression.md` 写报告：
- mockup vs 实际差异
- 已修复 / 待修复项

- [ ] **Step 5: Commit**

```bash
git add docs/issues/2026-08-ui-redesign-regression.md web-actual-empty.png
git commit -m "docs: visual regression report — chat-first refactor"
```

---

### Task 14: 运行 ruff + 全部测试

**Files:**
- Read: `ruff check .` output

- [ ] **Step 1: 运行 ruff**

```bash
ruff check .
```

Expected: 0 errors

- [ ] **Step 2: 修复任何 ruff 错误**

对每个 ruff error：
- `ruff check . --fix` 自动修复简单的
- 手动修复复杂的（unused imports、line length 等）

- [ ] **Step 3: 运行全部默认测试**

```bash
pytest -m "not live and not network" --tb=short -q
```

Expected: 全部 PASS

- [ ] **Step 4: 修复任何测试失败**

对每个 FAIL：
- 阅读 traceback
- 判断是测试 bug 还是代码 bug
- 修复并重跑

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "chore: ruff clean + tests green — chat-first refactor ready"
```

---

## Phase 6: 文档 + CHANGELOG

### Task 15: 更新 CHANGELOG + AGENTS.md

**Files:**
- Modify: `CHANGELOG.md`
- Modify: `harness/AGENT_CONTEXT.md`

- [ ] **Step 1: 在 CHANGELOG 添加版本条目**

```markdown
## [Unreleased]

### Added
- **feat(web): UI 重构 · chat-first 单视图 (spec 2026-08-06)**
  - 删 5 tab 路由 → 单 chat-first 视图（顶栏 + 聊天 + 输入）
  - 拆 console.js (5671 → 6 模块): chat / timeline / popover / drawer / sse / utils
  - 重写 base.html: 新顶栏 + 抽屉 + popover 容器
  - 加深度思考时间轴: 5 角色 (Market/Event/Analysis/Risk/Moderator) + Round 分隔
  - VERDICT 高潮卡: 投票可视化 + 置信度仪表 + Moderator 推理
  - 最终回复 3-callout: 关键观点/风险提示/行动建议 + 3 action 按钮
  - 抽屉 2 tab (LLM API Key + 数据采集): Provider 选择器 + 数据 popover
  - 17 处 emoji → SVG 图标 (Lucide/Tabler 风格)
  - 入场动画: 7 段 staggered + 终帧持续微动

### Changed
- 5 tab 路由 (`#roundtable` `#portfolio` `#risk` `#data` `#account`) 完全删除
- API 路径 `/api/v1/*` 保持不变
```

- [ ] **Step 2: 更新 harness/AGENT_CONTEXT.md**

```markdown
### 2026-08-06 · UI 重构 · chat-first 单视图
- **架构**: 5 tab → 1 chat 视图（顶栏 + 聊天 + 输入）+ 抽屉（2 tab）
- **模块拆分**: console.js → chat.js / timeline.js / popover.js / drawer.js / sse.js / utils.js
- **新组件**: 深度思考时间轴 / VERDICT 高潮卡 / 3-callout 最终回复 / Provider 选择器 / 数据 popover
- **视觉**: 玻璃磨砂顶栏 + 焦橙红品牌 + 5 状态色 + 纸面暖米底
- **图标**: 17 处 emoji → SVG（Lucide / Tabler 线条风格，stroke=2.2 currentColor）
- **契约审计**: docs/research/frontend-backend-contract-2026-08-06.md
```

- [ ] **Step 3: Commit**

```bash
git add CHANGELOG.md harness/AGENT_CONTEXT.md
git commit -m "docs: changelog + AGENT_CONTEXT — chat-first refactor entry"
```

---

## 完成清单

- [ ] Task 1: console.js 审计
- [ ] Task 2: utils.js 模块
- [ ] Task 3: sse.js 模块
- [ ] Task 4: chat.js 模块
- [ ] Task 5: timeline.js 模块
- [ ] Task 6: popover.js 模块
- [ ] Task 7: drawer.js 模块
- [ ] Task 8: 重写 base.html
- [ ] Task 9: app.css 新样式
- [ ] Task 10: main.js 整合
- [ ] Task 11: 契约审计脚本
- [ ] Task 12: 契约快照测试
- [ ] Task 13: 静态截图回归
- [ ] Task 14: ruff + 全部测试
- [ ] Task 15: CHANGELOG + AGENT_CONTEXT

---

## 执行选项

实施完成路径（选哪个）：

**1. Subagent-Driven** (推荐) - 每个 Task 派遣一个 fresh subagent，task 间审查 + 快速迭代

**2. Inline Execution** - 当前会话内执行，批量 + checkpoint 审查

回我：1 或 2。