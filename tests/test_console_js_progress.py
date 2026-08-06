"""Smoke tests for ``console.js`` build_cache progress UI.

Why this exists
---------------
The build_cache progress events are rendered by JavaScript in
``web/static/console.js`` via the :func:`renderBuildCacheProgress` helper
and a small DOM card in ``templates/base.html``. The Python side is well
covered by pytest; the JavaScript side has only a ``node --check`` syntax
gate. These tests run ``renderBuildCacheProgress`` against a minimal DOM
stub via Node so we can catch regressions in the state machine
(card visibility, elapsed formatting, class transitions) without spinning
up a browser.

The script under test is **extracted** from ``console.js`` so we do not
have to import the entire 4600-line file (which depends on the global
``document``/``window`` objects). The extraction is intentionally
mechanical: take the helper functions verbatim.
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

_SCRIPT_TEMPLATE = r"""
// Minimal DOM stub: only the methods used by renderBuildCacheProgress and
// its helpers. Anything else throws — that is intentional, it surfaces
// accidental DOM-API drift.
class StubEl {
  constructor(id) {
    this.id = id;
    this.textContent = '';
    this.hidden = true;
    this.dataset = {};
    this.children = [];
    this._classes = new Set();
  }
  appendChild(child) {
    // 从旧父节点移除 (wrapBuildCacheCollapsible 搬移 children 依赖此行为).
    if (child._parent) {
      const idx = child._parent.children.indexOf(child);
      if (idx !== -1) child._parent.children.splice(idx, 1);
    }
    child._parent = this;
    this.children.push(child);
    return child;
  }
  get firstChild() {
    return this.children[0] || null;
  }
  set classList(_) { /* satisfy static analysis */
    throw new Error('classList should be a getter, not a setter');
  }
  get classList() {
    const set = this._classes;
    return {
      add: (c) => set.add(c),
      remove: (...cs) => cs.forEach((c) => set.delete(c)),
      contains: (c) => set.has(c),
    };
  }
  attrs() {
    return {
      id: this.id,
      hidden: this.hidden,
      textContent: this.textContent,
      classes: Array.from(this._classes).sort(),
    };
  }
}
const elements = new Map();
[
  'buildCacheProgress',
  'buildCacheElapsed',
  'buildCacheStage',
  'liveStatusTitle',
  'liveStatusDetail',
  'rtVerdict',
  'meetingClock',
  'activeSpeaker',
].forEach((id) => elements.set(id, new StubEl(id)));

global.document = {
  getElementById: (id) => (elements.has(id) ? elements.get(id) : null),
  createElement: (tag) => new StubEl(tag),
};
// `$` is the module-level helper from console.js. The extracted function
// depends on it; inject a local binding before eval so the helper resolves.
global.$ = (id) => document.getElementById(id);
global.window = { __v5: { renderEvidenceKpi: () => {} } };
global.setTimeout = (fn, _ms) => {
  fn();
  return 0;
};
global.setInterval = () => 0;
global.clearInterval = () => {};
// ``renderBuildCacheProgress`` also calls ``setLiveStatus`` and
// ``appendSystemTurn`` (defined elsewhere in console.js). Stub them as
// no-ops so the helper runs in isolation.
global.setLiveStatus = () => {};
global.appendSystemTurn = () => {};
global.setPhase = () => {};

// Append a tiny logger so uncaught exceptions during extract-eval surface
// in the test output rather than being silently swallowed.
function fail(msg) {
  console.log(JSON.stringify({ error: msg }));
  process.exit(1);
}

// Extract the two helpers from console.js via simple line slicing.
const fs = require('fs');
const src = fs.readFileSync(process.env.CONSOLE_JS_PATH, 'utf8');
const lines = src.split('\n');

// Find the body of ``formatBuildCacheElapsed`` and ``renderBuildCacheProgress``.
// We look for the marker comments we wrote in the patch so the test stays
// robust against unrelated code motion above the helpers.
function extractFn(name) {
  const startMarker = `function ${name}(`;
  let start = -1;
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].includes(startMarker)) { start = i; break; }
  }
  if (start === -1) fail(`could not find ${name}`);
  // Walk to matching closing brace at the same indent as `function name(`
  const baseIndent = lines[start].search(/\S/);
  let depth = 0;
  let end = -1;
  for (let i = start; i < lines.length; i++) {
    const line = lines[i];
    for (let c of line) {
      if (c === '{') depth++;
      else if (c === '}') {
        depth--;
        if (depth === 0) { end = i; break; }
      }
    }
    if (end !== -1) break;
  }
  if (end === -1) fail(`could not balance braces for ${name}`);
  return lines.slice(start, end + 1).join('\n');
}

try {
  eval(extractFn('formatBuildCacheElapsed'));
  eval(extractFn('wrapBuildCacheCollapsible'));
  eval(extractFn('renderBuildCacheProgress'));
} catch (e) {
  fail('eval failed: ' + e.message);
}

// Drive the state machine and emit a JSON snapshot for the Python side to
// assert against. Each event is sent as a single object on stdin to keep
// the harness simple.
function snapshot() {
  return {
    card: elements.get('buildCacheProgress').attrs(),
    elapsed: elements.get('buildCacheElapsed').attrs(),
    stage: elements.get('buildCacheStage').attrs(),
  };
}

const events = JSON.parse(process.env.EVENTS_JSON || '[]');
for (const ev of events) {
  try {
    renderBuildCacheProgress(ev);
  } catch (e) {
    fail('renderBuildCacheProgress threw on ' + JSON.stringify(ev) + ': ' + e.message);
  }
}
console.log(JSON.stringify({ ok: true, snapshot: snapshot() }));
"""


def _run_node(events: list[dict]) -> dict:
    """Run the extracted helpers in a Node sandbox and return the final DOM snapshot."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available on PATH")
    proc = subprocess.run(
        [node, "-e", _SCRIPT_TEMPLATE],
        env={
            "CONSOLE_JS_PATH": str(CONSOLE_JS),
            "EVENTS_JSON": json.dumps(events),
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
    return result["snapshot"]


def test_format_elapsed_branches() -> None:
    """Spot-check the elapsed formatter so it stays inside the chip."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available on PATH")
    # Pull the helper out and call it with a few values.
    src = CONSOLE_JS.read_text(encoding="utf-8")
    start = src.find("function formatBuildCacheElapsed(")
    assert start != -1, "formatBuildCacheElapsed not found"
    # Find matching closing brace
    depth = 0
    end = start
    for i in range(start, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    snippet = src[start:end]
    proc = subprocess.run(
        [
            node,
            "-e",
            f"{snippet}\nfor (const s of [0, 7, 59, 60, 199, 3600, 3725]) {{"
            "console.log(s, '->', formatBuildCacheElapsed(s)); }",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    pairs = dict(
        line.split(" -> ")
        for line in proc.stdout.strip().splitlines()
        if " -> " in line
    )
    assert pairs["0"] == "0s"
    assert pairs["7"] == "7s"
    assert pairs["59"] == "59s"
    assert pairs["60"] == "1m00s"
    assert pairs["199"] == "3m19s"
    assert pairs["3600"] == "1h00m"
    assert pairs["3725"] == "1h02m"


def test_build_cache_start_makes_card_visible() -> None:
    snap = _run_node(
        [
            {
                "type": "build_cache_start",
                "trade_date": "2026-08-05",
                "elapsed_s": 0,
            }
        ]
    )
    assert snap["card"]["hidden"] is False
    assert snap["card"]["classes"] == []
    assert snap["elapsed"]["textContent"] == "0s"
    assert "2026-08-05" in snap["stage"]["textContent"]


def test_progress_updates_stage_text() -> None:
    snap = _run_node(
        [
            {"type": "build_cache_start", "trade_date": "2026-08-05", "elapsed_s": 0},
            {
                "type": "build_cache_progress",
                "elapsed_s": 12,
                "stage": "Sector ranking: 270 sectors ranked",
                "level": "INFO",
            },
        ]
    )
    assert "Sector ranking" in snap["stage"]["textContent"]
    assert snap["elapsed"]["textContent"] == "12s"


def test_complete_marks_done_and_includes_elapsed() -> None:
    snap = _run_node(
        [
            {"type": "build_cache_start", "trade_date": "2026-08-05", "elapsed_s": 0},
            {
                "type": "build_cache_progress",
                "elapsed_s": 60,
                "stage": "Building…",
                "level": "INFO",
            },
            {
                "type": "build_cache_complete",
                "elapsed_s": 230,
                "worker_alive": False,
            },
        ]
    )
    assert "is-done" in snap["card"]["classes"]
    assert "is-error" not in snap["card"]["classes"]
    # 230s is rendered via formatBuildCacheElapsed → "3m50s".
    assert "3m50s" in snap["stage"]["textContent"]
    assert "扫描缓存就绪" in snap["stage"]["textContent"]


def test_error_marks_error_and_does_not_clear_done() -> None:
    """An error after complete should still flip the card to error."""
    snap = _run_node(
        [
            {"type": "build_cache_start", "trade_date": "2026-08-05", "elapsed_s": 0},
            {
                "type": "build_cache_complete",
                "elapsed_s": 5,
                "worker_alive": False,
            },
            {
                "type": "build_cache_error",
                "elapsed_s": 6,
                "message": "vendor timeout",
            },
        ]
    )
    assert "is-error" in snap["card"]["classes"]
    assert "is-done" not in snap["card"]["classes"]
    assert "vendor timeout" in snap["stage"]["textContent"]


def test_heartbeat_only_updates_elapsed() -> None:
    """Heartbeat should not blank out the previous stage text."""
    snap = _run_node(
        [
            {"type": "build_cache_start", "trade_date": "2026-08-05", "elapsed_s": 0},
            {
                "type": "build_cache_progress",
                "elapsed_s": 10,
                "stage": "Sector ranking: 270 sectors ranked",
            },
            {"type": "build_cache_heartbeat", "elapsed_s": 15},
        ]
    )
    assert "Sector ranking" in snap["stage"]["textContent"]
    assert snap["elapsed"]["textContent"] == "15s"
