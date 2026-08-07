"""Smoke tests for web/static/shortcuts.js — keyboard shortcuts (r / n / / / Esc).

Uses dynamic import() like the other console JS tests. shortcuts.js is
dependency-injectable (no window/document at module scope) so all logic is
testable in node.
"""

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SHORTCUTS = REPO / "src/advanced_trading_agent/web/static/shortcuts.js"
URL = SHORTCUTS.as_uri()


def _run(js):
    full = f"import('{URL}').then(m => {{ {js} }}).catch(e => {{ console.error(e.message); process.exit(2); }})"
    return subprocess.run(
        ["node", "--input-type=module", "-e", full],
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_should_ignore_typing_targets():
    js = """
    const cases = ['INPUT', 'TEXTAREA', 'SELECT'];
    for (const tag of cases) {
      if (!m.shouldIgnore({ key: '/', ctrlKey: false, metaKey: false, altKey: false, target: { tagName: tag } }))
        process.exit(1);
    }
    // contenteditable
    if (!m.shouldIgnore({ key: '/', target: { tagName: 'DIV', isContentEditable: true } })) process.exit(1);
    // plain body → not ignored
    if (m.shouldIgnore({ key: '/', target: { tagName: 'BODY' } })) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_should_ignore_modifier_keys():
    js = """
    const base = { key: 'n', target: { tagName: 'BODY' } };
    if (!m.shouldIgnore({ ...base, ctrlKey: true })) process.exit(1);
    if (!m.shouldIgnore({ ...base, metaKey: true })) process.exit(1);
    if (!m.shouldIgnore({ ...base, altKey: true })) process.exit(1);
    if (m.shouldIgnore({ ...base, ctrlKey: false, metaKey: false, altKey: false })) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_slash_focuses_composer():
    js = """
    let focused = 0, prevented = 0;
    m.handleKeydown({ key: '/', preventDefault: () => prevented++, target: { tagName: 'BODY' } }, {
      onFocus: () => focused++,
    });
    if (focused !== 1 || prevented !== 1) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_n_new_and_r_retry():
    js = """
    let called = [];
    const handlers = { onNew: () => called.push('new'), onRetry: () => called.push('retry'), onFocus: () => called.push('focus'), onEsc: () => called.push('esc') };
    const e = (key) => ({ key, preventDefault: () => {}, target: { tagName: 'BODY' } });
    m.handleKeydown(e('n'), handlers);
    m.handleKeydown(e('r'), handlers);
    if (called.join(',') !== 'new,retry') process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_escape_handled_and_unknown_ignored():
    js = """
    let esc = 0, other = 0;
    const handlers = { onEsc: () => esc++, onRetry: () => other++ };
    const e = (key) => ({ key, preventDefault: () => {}, target: { tagName: 'BODY' } });
    m.handleKeydown(e('Escape'), handlers);
    m.handleKeydown(e('x'), handlers);   // unknown → nothing
    m.handleKeydown(e('Shift'), handlers); // modifier key name → nothing
    if (esc !== 1 || other !== 0) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_initShortcuts_wires_window_keydown():
    js = """
    let captured = null;
    const fakeWin = { addEventListener: (type, fn) => { captured = { type, fn }; } };
    const handlers = { onFocus: () => {} };
    m.initShortcuts(fakeWin, handlers);
    if (!captured || captured.type !== 'keydown') process.exit(1);
    // dispatch through the captured handler
    let called = 0;
    captured.fn({ key: 'n', preventDefault: () => {}, target: { tagName: 'BODY' } });
    if (called !== 0) process.exit(1); // handlers.onNew not set → no crash
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
