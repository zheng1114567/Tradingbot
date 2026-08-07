"""Smoke tests for web/static/utils.js — uses dynamic import()."""

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UTILS = REPO / "src/advanced_trading_agent/web/static/utils.js"

# Use file:// URL so node can dynamic import
URL = UTILS.as_uri()


def _run(js):
    """Run js that dynamically imports the module via import()."""
    full = f"import('{URL}').then(m => {{ {js} }}).catch(e => {{ console.error(e.message); process.exit(2); }})"
    return subprocess.run(
        ["node", "--input-type=module", "-e", full],
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_role_color():
    js = """
    if (m.roleColor('market') !== '#5a7a8a') process.exit(1);
    if (m.roleColor('risk') !== '#a85046') process.exit(1);
    if (m.roleColor('unknown') !== '#9c8e7c') process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_format_stance_chip():
    js = """
    const html = m.formatStanceChip('RECOMMEND');
    if (!html.includes('RECOMMEND') || !html.includes('#4f7558')) process.exit(1);
    const html2 = m.formatStanceChip('NEUTRAL');
    if (!html2.includes('neutral')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_format_elapsed():
    js = """
    if (m.formatElapsed(45) !== '45s') process.exit(1);
    if (m.formatElapsed(125) !== '2:05') process.exit(1);
    if (m.formatElapsed(3725) !== '1:02:05') process.exit(1);
    if (m.formatElapsed(0) !== '0s') process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_escape_html():
    js = """
    if (m.escapeHtml('<script>') !== '&lt;script&gt;') process.exit(1);
    if (m.escapeHtml('a&b') !== 'a&amp;b') process.exit(1);
    if (m.escapeHtml(null) !== '') process.exit(1);
    if (m.escapeHtml(undefined) !== '') process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
