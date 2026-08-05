"""Regression tests for ``.data-gate-step`` click binding (Phase 0.7).

The 5-step progress track in the data preparation panel (start / scan /
shared / per-ticker / end) is rendered as ``<div class="data-gate-step">``
elements. Phase 0.7 made them clickable so users can re-run the data
collection by tapping any step, instead of hunting for the
"重新采集" / "重试数据源" buttons elsewhere on the page.

Because the binding lives inside a 4600-line IIFE we cannot import the
file directly. Instead, we extract the binding loop (the 18 lines that
forEach over ``.data-gate-step``) and run it in a Node sandbox with a
minimal DOM stub. The stub captures click + keydown events and tracks
calls to ``startDataGateFetch`` so we can assert:

  * all 5 steps get the right ``role="button"`` / ``tabindex="0"`` /
    ``aria-label`` attributes (a11y baseline);
  * clicking any step invokes ``startDataGateFetch`` exactly once;
  * pressing Enter or Space on a focused step also triggers the fetch
    (keyboard parity, since the visual elements remain ``<div>``s).

If a future refactor moves the binding out of the IIFE, drop the
extraction block and import the helper directly.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CONSOLE_JS = (
    REPO_ROOT / "src" / "advanced_trading_agent" / "web" / "static" / "console.js"
)

# 5 step names in execution order, matching base.html data-step attrs.
STEP_NAMES = ("start", "scan", "shared", "per-ticker", "end")

# The binding block we extract from console.js. We look for the
# comment marker we wrote in the patch so a later file move does not
# silently break the slice.
BINDING_MARKER = "// Phase 0.7: 5 步进度 (启动/扫描/共享/逐票/完成) 现在可以点击"

_SCRIPT_TEMPLATE = r"""
// Minimal DOM stub: 5 data-gate-step divs + 1 data-gate-progress parent.
class StubEl {
  constructor(tag, id) {
    this.tagName = (tag || 'DIV').toUpperCase();
    this.id = id || '';
    this.dataset = {};
    this.attrs = {};
    this.children = [];
    this.classList = {
      _set: new Set(),
      add: (c) => this.classList._set.add(c),
      remove: (c) => this.classList._set.delete(c),
      contains: (c) => this.classList._set.has(c),
    };
    this._listeners = Object.create(null);
    this.textContent = '';
  }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null; }
  hasAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name); }
  addEventListener(type, handler) {
    (this._listeners[type] || (this._listeners[type] = [])).push(handler);
  }
  dispatchEvent(ev) {
    const handlers = this._listeners[ev.type] || [];
    for (const h of handlers) h(ev);
  }
  querySelector(sel) {
    // Only the binding reads el.querySelector('strong') to read the label.
    return this.children.find(c => c.tagName === 'STRONG') || null;
  }
  appendChild(child) { this.children.push(child); }
  // Snapshot for assertions.
  snap() {
    return {
      attrs: { ...this.attrs },
      role: this.attrs.role || null,
      tabindex: this.attrs.tabindex || null,
      aria: this.attrs['aria-label'] || null,
      classList: Array.from(this.classList._set).sort(),
    };
  }
}

const stepNames = JSON.parse(process.env.STEP_NAMES_JSON);
const callLog = [];
const startDataGateFetch = () => { callLog.push('startDataGateFetch'); };

// Build 5 step divs with a <strong> child for the label.
const steps = stepNames.map(name => {
  const el = new StubEl('div', 'step-' + name);
  el.dataset.step = name;
  const strong = new StubEl('strong', '');
  strong.textContent = ({ start: '启动', scan: '扫描', shared: '共享', 'per-ticker': '逐票', end: '完成' })[name] || name;
  el.appendChild(strong);
  return el;
});

global.document = {
  querySelectorAll: (sel) => {
    if (sel === '.data-gate-step') return steps;
    return [];
  },
};
global.console = console;
global.window = { addEventListener: () => {} };

// Extract the binding block from console.js.
const fs = require('fs');
const src = fs.readFileSync(process.env.CONSOLE_JS_PATH, 'utf8').split('\n');
const startIdx = src.findIndex(l => l.includes(process.env.BINDING_MARKER));
if (startIdx === -1) {
  console.log(JSON.stringify({ error: 'binding marker not found' }));
  process.exit(1);
}
// The block opens with a `//` comment, then a forEach, then closes with `});`
// for the immediately-invoked function. We balance braces to find the close.
const sliceStart = startIdx;
let depth = 0;
let endIdx = -1;
for (let i = startIdx; i < src.length; i++) {
  for (const c of src[i]) {
    if (c === '{') depth++;
    else if (c === '}') {
      depth--;
      if (depth === 0) { endIdx = i; break; }
    }
  }
  if (endIdx !== -1) break;
}
if (endIdx === -1) {
  console.log(JSON.stringify({ error: 'could not balance binding block' }));
  process.exit(1);
}
const block = src.slice(sliceStart, endIdx + 1).join('\n');

try {
  eval(block);
} catch (e) {
  console.log(JSON.stringify({ error: 'eval failed: ' + e.message }));
  process.exit(1);
}

const operation = process.env.OPERATION || 'click';

// Drive a click (or keydown) on the requested step and snapshot the
// result. We snapshot *after* dispatch so any side-effects (e.g. label
// attribute writes) are captured.
const targetIdx = Number(process.env.TARGET_IDX || 0);
const target = steps[targetIdx];

if (operation === 'click') {
  target.dispatchEvent({ type: 'click' });
} else if (operation === 'enter') {
  target.dispatchEvent({ type: 'keydown', key: 'Enter', preventDefault: () => {} });
} else if (operation === 'space') {
  target.dispatchEvent({ type: 'keydown', key: ' ', preventDefault: () => {} });
} else if (operation === 'other-key') {
  // Sanity: a non-action key must NOT trigger the fetch.
  target.dispatchEvent({ type: 'keydown', key: 'a', preventDefault: () => {} });
}

const snap = steps.map(s => s.snap());
console.log(JSON.stringify({
  ok: true,
  callLog,
  steps: snap,
}));
"""


def _run(operation: str, target_idx: int = 0) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available on PATH")
    proc = subprocess.run(
        [node, "-e", _SCRIPT_TEMPLATE],
        env={
            "CONSOLE_JS_PATH": str(CONSOLE_JS),
            "STEP_NAMES_JSON": json.dumps(list(STEP_NAMES)),
            "OPERATION": operation,
            "TARGET_IDX": str(target_idx),
            "BINDING_MARKER": BINDING_MARKER,
        },
        capture_output=True,
        text=True,
        timeout=20,
    )
    if proc.returncode != 0:
        pytest.fail(
            f"node exit {proc.returncode}\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
        )
    out = proc.stdout.strip().splitlines()
    payload = next((ln for ln in out if ln.startswith("{")), "{}")
    result = json.loads(payload)
    if "error" in result:
        pytest.fail(f"node script reported: {result['error']}\nstderr: {proc.stderr}")
    return result


def test_binding_marker_still_present() -> None:
    """If someone moves the 5-step click binding out of the IIFE (or
    rewrites the comment), the extraction block above would silently
    return zero data. This test guards the marker line so a code move
    triggers a loud failure here, not a silent test rot."""
    src = CONSOLE_JS.read_text(encoding="utf-8")
    assert BINDING_MARKER in src, (
        f"binding marker {BINDING_MARKER!r} not found in console.js — "
        "the 5-step click binding was moved or rewritten. Update this "
        "test marker and the extraction block in _SCRIPT_TEMPLATE."
    )


@pytest.mark.parametrize("step_name", STEP_NAMES)
def test_each_step_gets_a11y_attributes(step_name: str) -> None:
    """Every step must end up as a proper button: role=button,
    tabindex=0 for keyboard focus, and a human-readable aria-label."""
    target_idx = list(STEP_NAMES).index(step_name)
    result = _run("click", target_idx=target_idx)
    snap = result["steps"][target_idx]
    assert snap["role"] == "button", f"step {step_name!r} missing role=button"
    assert snap["tabindex"] == "0", f"step {step_name!r} missing tabindex=0"
    assert snap["aria"], f"step {step_name!r} missing aria-label"
    # aria-label should mention the step's purpose + its Chinese name.
    assert "重跑数据采集" in snap["aria"]
    assert any(
        label in snap["aria"] for label in ("启动", "扫描", "共享", "逐票", "完成")
    )


@pytest.mark.parametrize("step_name", STEP_NAMES)
def test_clicking_any_step_invokes_start_data_gate_fetch(step_name: str) -> None:
    """All 5 steps must call startDataGateFetch exactly once when
    clicked. There is no per-step shortcut because the back-end 5-step
    pipeline is sequential — clicking step N still re-runs the whole
    audit flow, which is the desired UX."""
    target_idx = list(STEP_NAMES).index(step_name)
    result = _run("click", target_idx=target_idx)
    assert result["callLog"] == ["startDataGateFetch"], (
        f"step {step_name!r} click should invoke startDataGateFetch "
        f"once; got {result['callLog']!r}"
    )


def test_enter_key_triggers_fetch() -> None:
    """Keyboard parity: pressing Enter on a focused step must trigger the
    same fetch as a click — the underlying element is still a ``<div>``
    so we wire keydown ourselves."""
    result = _run("enter", target_idx=0)
    assert result["callLog"] == ["startDataGateFetch"]


def test_space_key_triggers_fetch() -> None:
    """Space is the other standard button activation key."""
    result = _run("space", target_idx=2)
    assert result["callLog"] == ["startDataGateFetch"]


def test_other_keys_do_not_trigger_fetch() -> None:
    """A non-activation key (e.g. 'a') must not start a fetch — guards
    against future regressions that attach a wildcard handler."""
    result = _run("other-key", target_idx=1)
    assert result["callLog"] == []
