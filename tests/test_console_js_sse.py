"""Smoke tests for web/static/sse.js — uses dynamic import()."""

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SSE = REPO / "src/advanced_trading_agent/web/static/sse.js"
URL = SSE.as_uri()


def _run(js):
    full = f"import('{URL}').then(m => {{ {js} }}).catch(e => {{ console.error(e.message); process.exit(2); }})"
    return subprocess.run(
        ["node", "--input-type=module", "-e", full],
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_parse_data_only_event():
    js = """
    const raw = 'data: {"type":"test","foo":1}\\n\\n';
    const ev = m.parseSSEEvent(raw);
    if (!ev || ev.type !== 'test' || ev.foo !== 1) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_returns_null_for_comment_only():
    js = """
    const raw = ': keepalive\\n\\n';
    const ev = m.parseSSEEvent(raw);
    if (ev !== null) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_handles_multiline_data():
    # Multiline data within ONE data: field is concatenated per SSE spec.
    js = """
    const raw = 'data: {\"a\":1,\\ndata: \"b\":2}\\n\\n';
    const ev = m.parseSSEEvent(raw);
    if (!ev || ev.a !== 1 || ev.b !== 2) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_handles_empty():
    js = """
    if (m.parseSSEEvent('') !== null) process.exit(1);
    if (m.parseSSEEvent(null) !== null) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_connectSSE_reports_status_transitions():
    """connectSSE emits connecting → open → retrying → closed via onStatus."""
    js = """
    let es = null;
    globalThis.EventSource = class {
      constructor(url) { this.url = url; es = this; }
      close() { this.closed = true; }
    };
    const statuses = [];
    const handle = m.connectSSE('http://x/stream', () => {}, (s) => statuses.push(s));
    if (statuses[0] !== 'connecting') process.exit(1);
    if (es.onopen) es.onopen();
    if (statuses[1] !== 'open') process.exit(1);
    if (es.onerror) es.onerror();
    if (statuses[2] !== 'retrying') process.exit(1);
    handle.close();
    if (statuses[3] !== 'closed') process.exit(1);
    if (statuses.join(',') !== 'connecting,open,retrying,closed') process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_connectSSE_status_optional_callback():
    """onStatus is optional — no crash when omitted."""
    js = """
    globalThis.EventSource = class {
      constructor(url) { this.es = this; }
      close() {}
    };
    const handle = m.connectSSE('http://x/stream', () => {});
    if (!handle || typeof handle.close !== 'function') process.exit(1);
    handle.close();
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
