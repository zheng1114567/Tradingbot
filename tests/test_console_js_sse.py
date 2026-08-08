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


def test_connectSSE_onmessage_dispatches_events():
    """onmessage should directly JSON.parse e.data and dispatch events.

    Regression test for the 2026-08-08 bug where the old buffer/parseSSEEvent
    approach dropped ALL events because EventSource e.data doesn't contain
    the 'data:' prefix that parseSSEEvent expects.
    """
    js = """
    let es_ref = null;
    globalThis.EventSource = class {
      constructor(url) { this.url = url; es_ref = this; }
      close() { this.closed = true; }
    };
    const events = [];
    const handle = m.connectSSE('http://x/stream', (ev) => events.push(ev));
    if (!es_ref || !es_ref.onmessage) process.exit(1);

    // Simulate EventSource dispatching events — e.data is pure JSON (no 'data:' prefix)
    es_ref.onmessage({ data: '{"type":"conversation_started","agents":[]}' });
    es_ref.onmessage({ data: '{"type":"round_divider","round":1}' });
    es_ref.onmessage({ data: '{"type":"agent_evidence","role":"market","stance":"support"}' });
    es_ref.onmessage({ data: '{"type":"stream_end","ok":true}' });

    if (events.length !== 3) process.exit(1);  // stream_end doesn't go to onEvent
    if (events[0].type !== 'conversation_started') process.exit(1);
    if (events[1].type !== 'round_divider') process.exit(1);
    if (events[2].type !== 'agent_evidence') process.exit(1);
    if (!es_ref.closed) process.exit(1);  // stream_end should close the EventSource
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_connectSSE_onmessage_handles_error_event():
    """A server 'error' event should close the SSE and dispatch the error."""
    js = """
    let es_ref = null;
    globalThis.EventSource = class {
      constructor(url) { this.url = url; es_ref = this; }
      close() { this.closed = true; }
    };
    const events = [];
    m.connectSSE('http://x/stream', (ev) => events.push(ev));
    es_ref.onmessage({ data: '{"type":"error","message":"session expired"}' });
    if (events.length !== 1) process.exit(1);
    if (events[0].type !== 'error') process.exit(1);
    if (!es_ref.closed) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_connectSSE_onmessage_ignores_non_json():
    """Non-JSON data (e.g. heartbeat) should be silently ignored."""
    js = """
    let es_ref = null;
    globalThis.EventSource = class {
      constructor(url) { this.url = url; es_ref = this; }
      close() { this.closed = true; }
    };
    const events = [];
    m.connectSSE('http://x/stream', (ev) => events.push(ev));
    es_ref.onmessage({ data: 'heartbeat' });
    es_ref.onmessage({ data: '' });
    es_ref.onmessage({ data: null });
    if (events.length !== 0) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_connectSSE_stream_end_reports_ended_status():
    """D6: stream_end sentinel → onStatus 'ended' (非 'closed'), EventSource 被 close.

    'closed' 还由手动 close() 触发 (sendMessage 关旧连接), 不能当流终结信号;
    'ended' 是流自然结束的无歧义信号 — main.js 靠它兜底清理 placeholder。
    """
    js = """
    let es_ref = null;
    globalThis.EventSource = class {
      constructor(url) { this.url = url; es_ref = this; }
      close() { this.closed = true; }
    };
    const statuses = [];
    m.connectSSE('http://x/stream', () => {}, (s) => statuses.push(s));
    es_ref.onmessage({ data: '{"type":"stream_end","ok":true}' });
    if (statuses[statuses.length - 1] !== 'ended') process.exit(1);
    if (!es_ref.closed) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
