"""Tests for web/static/timeline.js — renderRoleCards / updateRoleCard / setRoleCardState / toggleRoleCard."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
WEB_STATIC = REPO / "src" / "advanced_trading_agent" / "web" / "static"


def _run_node(script: str) -> dict:
    """Run a Node.js snippet with jsdom + loadESM and return parsed JSON result.

    test_runner.mjs 必须位于仓库根: eval 内的相对 import 以 runner 自身位置为基准,
    计划脚本使用 './src/advanced_trading_agent/web/static/timeline.js' 路径。
    """
    runner = REPO / "test_runner.mjs"
    if not runner.exists():
        pytest.skip("test_runner.mjs not yet created (Task 3 final step)")
    out = subprocess.run(
        ["node", str(runner), script],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if out.returncode != 0:
        pytest.fail(f"node script failed: {out.stderr}\n--- script ---\n{script}")
    return json.loads(out.stdout)


def test_render_role_cards_emits_5_cards_all_collapsed():
    agents = [
        {"role": "market",    "stance": "neutral"},
        {"role": "event",     "stance": "neutral"},
        {"role": "analysis",  "stance": "neutral"},
        {"role": "risk",      "stance": "neutral"},
        {"role": "moderator", "stance": "neutral"},
    ]
    result = _run_node(f"""
        const {{ renderRoleCards }} = await import('./src/advanced_trading_agent/web/static/timeline.js');
        const html = renderRoleCards({json.dumps(agents)});
        const m = html.match(/data-seat="[^"]+"/g);
        return {{
            count: m ? m.length : 0,
            seats: m ? m.map(s => s.match(/"([^"]+)"/)[1]) : [],
            expandedAny: /data-expanded="true"/.test(html),
        }};
    """)
    assert result["count"] == 5, f"expected 5 cards, got {result}"
    assert result["seats"] == ["market", "event", "analysis", "risk", "moderator"], result
    assert result["expandedAny"] is False, "all cards must default to collapsed"


def test_render_role_cards_role_names_use_role_label():
    agents = [{"role": "market", "stance": "neutral"}]
    result = _run_node(f"""
        const {{ renderRoleCards }} = await import('./src/advanced_trading_agent/web/static/timeline.js');
        const html = renderRoleCards({json.dumps(agents)});
        return {{ hasMarketName: html.includes('Market') }};
    """)
    assert result["hasMarketName"] is True


def test_update_role_card_sets_stand_and_summary():
    """updateRoleCard 必须在 DOM 上更新对应 seat 的立场 + 完整报告."""
    if not (REPO / "test_runner.mjs").exists():
        pytest.skip("test_runner.mjs not yet created")
    result = _run_node("""
        const { renderRoleCards } = await import('./src/advanced_trading_agent/web/static/timeline.js');
        const { updateRoleCard } = await import('./src/advanced_trading_agent/web/static/timeline.js');
        const host = document.createElement('div');
        host.innerHTML = renderRoleCards([
            {role: 'market', stance: 'neutral'},
            {role: 'event',  stance: 'neutral'},
        ]);
        document.body.appendChild(host);
        updateRoleCard('market', {
            role: 'market', stance: 'RECOMMEND', conf: 0.82, ts: '12:34',
            summary: '今日 A 股科技板块资金净流入 +12.3 亿。',
            sources: ['ev_001', 'ev_002'],
            round: 1,
        });
        const card = document.querySelector('.role-card[data-seat="market"]');
        return {
            stance: card.querySelector('.stance').textContent.trim(),
            expanded: card.dataset.expanded,
            summary: card.querySelector('.role-card-summary').textContent.trim(),
            conf: card.querySelector('.role-card-conf-num').textContent,
            sources: Array.from(card.querySelectorAll('.role-card-sources .tl-source')).map(e => e.textContent),
        };
    """)
    assert 'RECOMMEND' in result['stance'], result
    assert result['summary'].startswith('今日 A 股'), result
    assert result['conf'] == '0.82', result
    assert 'ev_001' in result['sources'], result
    assert result['expanded'] == 'false', result


def test_set_role_card_state_speaking():
    if not (REPO / "test_runner.mjs").exists():
        pytest.skip("test_runner.mjs not yet created")
    result = _run_node("""
        const { renderRoleCards, setRoleCardState } = await import('./src/advanced_trading_agent/web/static/timeline.js');
        const host = document.createElement('div');
        host.innerHTML = renderRoleCards([{role: 'market', stance: 'neutral'}]);
        document.body.appendChild(host);
        setRoleCardState('market', 'speaking');
        const status = document.querySelector('.role-card[data-seat="market"] .role-card-status-text');
        return { text: status.textContent, classes: status.className };
    """)
    assert '深度思考' in result['text'], result
    assert 'is-speaking' in result['classes'], result


def test_toggle_role_card_click_toggles_expanded():
    if not (REPO / "test_runner.mjs").exists():
        pytest.skip("test_runner.mjs not yet created")
    result = _run_node("""
        const { renderRoleCards, toggleRoleCard } = await import('./src/advanced_trading_agent/web/static/timeline.js');
        const host = document.createElement('div');
        host.innerHTML = renderRoleCards([{role: 'market', stance: 'neutral'}]);
        document.body.appendChild(host);
        toggleRoleCard('market');
        const after1 = document.querySelector('.role-card[data-seat="market"]').dataset.expanded;
        toggleRoleCard('market');
        const after2 = document.querySelector('.role-card[data-seat="market"]').dataset.expanded;
        return { after1, after2 };
    """)
    assert result['after1'] == 'true', result
    assert result['after2'] == 'false', result


def test_render_role_cards_empty_agents_falls_back_to_5_roles():
    """后端 conversation_started 的 agents 可能为空数组 — 兜底渲染 5 张标准卡."""
    result = _run_node("""
        const { renderRoleCards } = await import('./src/advanced_trading_agent/web/static/timeline.js');
        const html = renderRoleCards([]);
        const m = html.match(/data-seat="[^"]+"/g);
        return {
            count: m ? m.length : 0,
            seats: m ? m.map(s => s.match(/"([^"]+)"/)[1]) : [],
        };
    """)
    assert result['count'] == 5, result
    assert result['seats'] == ['market', 'event', 'analysis', 'risk', 'moderator'], result


def test_collapse_all_role_cards_after_stream():
    """流式全部跑完后 collapseAllRoleCards 把全部卡收拢成折叠态."""
    result = _run_node("""
        const { renderRoleCards, toggleRoleCard, collapseAllRoleCards } = await import('./src/advanced_trading_agent/web/static/timeline.js');
        const host = document.createElement('div');
        host.innerHTML = renderRoleCards([
            {role: 'market', stance: 'neutral'},
            {role: 'event',  stance: 'neutral'},
        ]);
        document.body.appendChild(host);
        toggleRoleCard('market');  // 展开第一张
        collapseAllRoleCards(document);
        const expanded = Array.from(document.querySelectorAll('.role-card[data-expanded="true"]'));
        return { expandedCount: expanded.length };
    """)
    assert result['expandedCount'] == 0, result
