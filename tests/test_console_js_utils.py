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


def test_format_time_seconds():
    """D8: formatTime(date, {seconds:true}) 输出 HH:MM:SS; 默认 HH:MM 不变 (chat.js 3 处调用零影响)."""
    js = """
    const d = new Date(2026, 0, 1, 9, 5, 7);
    if (m.formatTime(d) !== '09:05') process.exit(1);
    if (m.formatTime(d, { seconds: true }) !== '09:05:07') process.exit(1);
    // ISO 串解析 (后端 ts 带时区)
    const iso = new Date(2026, 0, 1, 9, 5, 7).toISOString();
    if (m.formatTime(iso, { seconds: true }) !== m.formatTime(new Date(iso), { seconds: true })) process.exit(1);
    // 无效日期 → ''
    if (m.formatTime('not-a-date', { seconds: true }) !== '') process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_md_empty_code_blocks_dropped():
    """D7-a: 空代码块 (仅语言标记 / 无换行) 不产生 <pre>; 非空代码块保留."""
    js = """
    const a = m.md('```json\\n\\n```');
    if (a.includes('<pre>')) process.exit(1);
    const b = m.md('```json```');
    if (b.includes('<pre>')) process.exit(1);
    const c = m.md('```python\\nx = 1\\n```');
    if (!c.includes('<pre>') || !c.includes('x = 1')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_md_trailing_whitespace_cleaned():
    """D7-b: 尾部 \\n\\n 不产生 </p><p>/<br> 尾巴; ## 标题输出 <h2>."""
    js = """
    const a = m.md('正文\\n\\n');
    if (a.endsWith('</p><p>') || a.endsWith('<br>')) process.exit(1);
    const b = m.md('## 标题\\n\\n正文');
    if (!b.includes('<h2>标题</h2>')) process.exit(1);
    const c = m.md('列表\\n\\n- a\\n- b\\n\\n');
    if (c.endsWith('<br>') || c.endsWith('</p><p>')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
