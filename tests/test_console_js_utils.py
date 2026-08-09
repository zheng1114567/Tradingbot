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
    if (m.roleColor('market') !== '#6B89A8') process.exit(1);
    if (m.roleColor('risk') !== '#9E5A52') process.exit(1);
    if (m.roleColor('unknown') !== '#9c8e7c') process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_format_stance_chip():
    js = """
    const html = m.formatStanceChip('RECOMMEND');
    if (!html.includes('RECOMMEND') || !html.includes('#4A7C59')) process.exit(1);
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


def test_md_renders_standard_and_fuzzy_tables_without_swallowing_following_text():
    """Markdown tables render deterministically, including a final row without newline."""
    js = """
    const standard = m.md('| 维度 | 判断 | 依据 |\\n|---|---|---|\\n| 市场 | WATCH | 数据不足 |');
    if (!standard.includes('<table class="md-table">') || !standard.includes('<td>WATCH</td>')) process.exit(1);

    const fuzzy = m.md('维度  判断  依据\\nMarket  WATCH  数据不足\\n| Risk | neutral | 流动性不足 |');
    if (!fuzzy.includes('<table class="md-table">') || !fuzzy.includes('<td>Risk</td>')) process.exit(1);

    const followed = m.md('| 维度 | 判断 |\\n|---|---|\\n| 市场 | WATCH |\\n\\n下一段普通文本');
    if (!followed.includes('</table><p>下一段普通文本</p>')) process.exit(1);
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


def test_table_pending_detects_incomplete_and_complete_tables():
    """tablePending 区分未完成/已完成表格 — 流式阶段不渲染半截表格."""
    js = """
    // 未完成: 只有表头行 (无分隔行)
    if (!m.tablePending('| 判断项 | 结论 |')) process.exit(1);
    // 未完成: 表头 + 分隔行, 还没有数据行
    if (!m.tablePending('| 判断项 | 结论 |\\n|---|---|')) process.exit(1);
    // 未完成: 有数据行但没有结尾空行 (末尾还在写)
    if (!m.tablePending('| 判断项 | 结论 |\\n|---|---|\\n| 动量 | 弱 |')) process.exit(1);
    // 已完成: 表格后有空行闭合
    if (m.tablePending('| 判断项 | 结论 |\\n|---|---|\\n| 动量 | 弱 |\\n\\n正文')) process.exit(1);
    // 无表格
    if (m.tablePending('普通文本，没有竖线')) process.exit(1);
    // null 安全
    if (m.tablePending(null)) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_md_debug_flag_does_not_break_rendering():
    """?md_debug=1 时 console 有输出且渲染结果不变 (格式/样式诊断)."""
    js = """
    globalThis.__MD_DEBUG = true;
    const logs = [];
    const origDebug = console.debug;
    const origWarn = console.warn;
    console.debug = (...a) => logs.push(a.join(' '));
    console.warn = (...a) => logs.push(a.join(' '));
    const html = m.md('| 判断项 | 结论 |\\n|---|---|\\n| 动量 | 弱 |');
    console.debug = origDebug;
    console.warn = origWarn;
    if (!html.includes('<table class="md-table">')) process.exit(1);
    if (!logs.some((l) => l.includes('[md-debug]'))) process.exit(1);
    if (!logs.some((l) => l.includes('表格渲染成功'))) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_md_multi_row_table_renders_all_rows_and_keeps_following_heading():
    """v13 修复: 多行表格完整渲染 (旧 multiline 正则只吃第一行); 表格后紧跟
    ## 标题不被吞 (块边界在标题替换前生效)."""
    js = """
    const a = m.md('| 判断项 | 结论 |\\n|---|---|\\n| 动量 | 弱 |\\n| 估值 | 低 |\\n| 拥挤 | 中 |\\n\\n## 标题');
    if ((a.match(/<td>/g) || []).length !== 6) process.exit(1);
    if (!a.includes('<h2>标题</h2>')) process.exit(1);

    const b = m.md('| 判断项 | 结论 |\\n|---|---|\\n| 动量 | 弱 |\\n| 估值 | 低 |\\n| 拥挤 | 中 |\\n## 标题');
    if ((b.match(/<td>/g) || []).length !== 6) process.exit(1);
    if (!b.includes('<h2>标题</h2>')) process.exit(1);

    const c = m.md('| A | B | C | D |\\n|---|---|---|---|\\n| 1 | 2 | 3 | 4 |\\n| 5 | 6 | 7 | 8 |\\n| 9 | 10 | 11 | 12 |');
    if ((c.match(/<td>/g) || []).length !== 12) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_md_table_cell_inline_bold_and_fuzzy_header():
    """v13: 表格单元格内 **加粗** 正常渲染 (表格在粗体替换前提取); fuzzy 表头
    (无 |) 也能渲染."""
    js = """
    const a = m.md('| 判断项 | 结论 |\\n|---|---|\\n| 动量 | **弱** |\\n| 估值 | [数据缺失: PE样本] |');
    if (!a.includes('<td><strong>弱</strong></td>')) process.exit(1);
    if (!a.includes('数据缺失')) process.exit(1);

    const b = m.md('维度  数值/判断  依据\\n| 动量 | 3/10 | 弱 |\\n| 估值 | 28% | 低 |');
    if (!b.includes('<table class="md-table">')) process.exit(1);
    if ((b.match(/<td>/g) || []).length !== 6) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"


def test_md_table_followed_by_list_or_json_not_swallowed():
    """v13: 表格后的列表 / JSON 块不被表格吞掉 (块边界终止规则)."""
    js = """
    const a = m.md('| 判断项 | 结论 |\\n|---|---|\\n| 动量 | 弱 |\\n| 估值 | 低 |\\n\\n- a\\n- b');
    if ((a.match(/<td>/g) || []).length !== 4) process.exit(1);
    if (!a.includes('<li>a</li>') || !a.includes('<li>b</li>')) process.exit(1);

    const b = m.md('| 判断项 | 结论 |\\n|---|---|\\n| 动量 | 弱 |\\n| 估值 | 低 |\\n\\n```json\\n{\"a\":1}\\n```');
    if ((b.match(/<td>/g) || []).length !== 4) process.exit(1);
    if (!b.includes('<pre>') || !b.includes('&quot;a&quot;')) process.exit(1);
    console.log('ok');
    """
    assert _run(js).stdout.strip() == "ok"
