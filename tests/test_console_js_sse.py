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
