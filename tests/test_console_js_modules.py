"""Smoke tests for chat/timeline/popover/drawer modules — uses dynamic import()."""

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STATIC = REPO / "src/advanced_trading_agent/web/static"


def _run(file, js):
    url = (STATIC / file).as_uri()
    full = f"import('{url}').then(m => {{ {js} }}).catch(e => {{ console.error(e.message); process.exit(2); }})"
    return subprocess.run(
        ["node", "--input-type=module", "-e", full],
        capture_output=True,
        text=True,
        timeout=15,
    )


# === chat.js ===
def test_render_user_message():
    js = """
    const html = m.renderUserMessage('hello');
    if (!html.includes('hello') || !html.includes('msg user')) process.exit(1);
    console.log('ok');
    """
    assert _run("chat.js", js).stdout.strip() == "ok"


def test_render_assistant_placeholder():
    js = """
    const html = m.renderAssistantPlaceholder('msg-1');
    if (!html.includes('msg-1') || !html.includes('bot')) process.exit(1);
    console.log('ok');
    """
    assert _run("chat.js", js).stdout.strip() == "ok"


# === timeline.js ===
def test_render_role_node():
    js = """
    const html = m.renderRoleNode({ role: 'market', stance: 'RECOMMEND', summary: '资金流入', sources: ['行情×3'], conf: 0.82, ts: '14:32' });
    if (!html.includes('Market')) process.exit(1);
    if (!html.includes('RECOMMEND')) process.exit(1);
    if (!html.includes('0.82')) process.exit(1);
    console.log('ok');
    """
    assert _run("timeline.js", js).stdout.strip() == "ok"


def test_render_round_divider():
    js = """
    if (!m.renderRoundDivider(2).includes('ROUND 2')) process.exit(1);
    console.log('ok');
    """
    assert _run("timeline.js", js).stdout.strip() == "ok"


def test_render_verdict_card():
    js = """
    const html = m.renderVerdictCard({
        decision: 'RECOMMEND', pressure: 'upgrade', confidence: 0.78,
        votes: { recommend: 4, watch: 1, neutral: 1 },
        sources: [{ text: '资金 +2', up: true }],
        reasoning: '资金面+技术面双重支持',
    });
    if (!html.includes('RECOMMEND') || !html.includes('0.78')) process.exit(1);
    console.log('ok');
    """
    assert _run("timeline.js", js).stdout.strip() == "ok"


def test_render_callout():
    js = """
    const html = m.renderCallout('point', '关键', '建议关注', '🎯');
    if (!html.includes('point') || !html.includes('关键')) process.exit(1);
    console.log('ok');
    """
    assert _run("timeline.js", js).stdout.strip() == "ok"


def test_render_final_reply():
    js = """
    const html = m.renderFinalReply({ summary: '建议关注新能源', risk_warnings: '波动率超阈', action_items: '明日建仓' });
    if (!html.includes('建议关注新能源')) process.exit(1);
    if (!html.includes('波动率超阈')) process.exit(1);
    if (!html.includes('明日建仓')) process.exit(1);
    console.log('ok');
    """
    assert _run("timeline.js", js).stdout.strip() == "ok"


# === popover.js ===
def test_render_progress_step():
    js = """
    const done = m.renderProgressStep({ idx: 1, label: '解析交易日', status: 'done', stat: '08-06' });
    if (!done.includes('done') || !done.includes('解析交易日')) process.exit(1);
    const active = m.renderProgressStep({ idx: 4, label: '逐票采集', status: 'active', stat: '3/8' });
    if (!active.includes('active')) process.exit(1);
    console.log('ok');
    """
    assert _run("popover.js", js).stdout.strip() == "ok"


def test_render_failure_pill():
    js = """
    const html = m.renderFailurePill('akshare', '新闻限流', '已切换');
    if (!html.includes('akshare') || !html.includes('新闻限流')) process.exit(1);
    console.log('ok');
    """
    assert _run("popover.js", js).stdout.strip() == "ok"


def test_render_popover():
    js = """
    const html = m.renderPopover({
        date: '2026-08-06', topN: 10,
        steps: [{ idx: 1, label: 'test', status: 'done', stat: 'ok' }],
        failures: [],
        state: 'ready',
    });
    if (!html.includes('数据准备') || !html.includes('ready')) process.exit(1);
    console.log('ok');
    """
    assert _run("popover.js", js).stdout.strip() == "ok"


# === drawer.js ===
def test_render_provider_chip():
    js = """
    const active = m.renderProviderChip({ id: 'minimax', name: 'MiniMax', meta: 'Text-01', active: true });
    if (!active.includes('MiniMax') || !active.includes('active')) process.exit(1);
    const inactive = m.renderProviderChip({ id: 'openai', name: 'OpenAI', meta: 'GPT-4o' });
    if (!inactive.includes('OpenAI') || inactive.includes('active')) process.exit(1);
    console.log('ok');
    """
    assert _run("drawer.js", js).stdout.strip() == "ok"


def test_render_api_key_section():
    js = """
    const html = m.renderApiKeySection({
        providers: [{ id: 'minimax', name: 'MiniMax', active: true }],
        apiKey: 'eyJh***', baseUrl: 'https://api.test/v1',
    });
    if (!html.includes('PROVIDER 选择')) process.exit(1);
    if (!html.includes('测试连接')) process.exit(1);
    console.log('ok');
    """
    assert _run("drawer.js", js).stdout.strip() == "ok"
