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
