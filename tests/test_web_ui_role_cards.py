"""CSS / JS 字符串契约测试: 验证角色卡改造的标识必须存在."""
from pathlib import Path

WEB_STATIC = Path(__file__).resolve().parents[1] / "src" / "advanced_trading_agent" / "web" / "static"
CSS = WEB_STATIC / "app-refined.css"
TIMELINE = WEB_STATIC / "timeline.js"
MAIN = WEB_STATIC / "main.js"


def test_css_has_role_cards_class():
    text = CSS.read_text(encoding="utf-8")
    assert ".role-cards {" in text, "missing .role-cards CSS rule"
    assert ".role-card {" in text, "missing .role-card CSS rule"
    assert ".role-card-head" in text, "missing .role-card-head CSS rule"
    assert ".role-card-body" in text, "missing .role-card-body CSS rule"


def test_css_vote_chip_removed():
    text = CSS.read_text(encoding="utf-8")
    assert ".vote-bar {" not in text, ".vote-bar must be removed"
    assert ".vote-chip {" not in text, ".vote-chip must be removed"
    assert ".stance-mark {" not in text, ".stance-mark must be removed"


def test_css_has_5_role_seat_color_rules():
    text = CSS.read_text(encoding="utf-8")
    for seat in ("market", "event", "analysis", "risk", "moderator"):
        assert f'.role-card[data-seat="{seat}"]' in text, f"missing {seat} border-left"


def test_timeline_exports_role_card_helpers():
    text = TIMELINE.read_text(encoding="utf-8")
    for name in ("renderRoleCards", "updateRoleCard", "setRoleCardState", "toggleRoleCard", "bindRoleCardClicks", "collapseAllRoleCards"):
        assert f"export function {name}" in text, f"timeline.js missing export {name}"


def test_main_imports_role_card_helpers():
    text = MAIN.read_text(encoding="utf-8")
    for name in ("renderRoleCards", "updateRoleCard", "setRoleCardState", "bindRoleCardClicks"):
        assert name in text, f"main.js missing import of {name}"


def test_main_no_longer_calls_render_role_node_in_agent_evidence():
    """agent_evidence 路由不再调 renderRoleNode（避免与 role-card 重复）."""
    text = MAIN.read_text(encoding="utf-8")
    # 找到 case 'agent_evidence' 的 case 体
    start = text.find("case 'agent_evidence':")
    end = text.find("break;", start)
    case_body = text[start:end]
    assert "renderRoleNode(ev)" not in case_body, f"agent_evidence must not call renderRoleNode; got: {case_body[:200]}"
    assert "updateRoleCard(" in case_body, f"agent_evidence must call updateRoleCard"


def test_main_renders_role_cards_in_think_header():
    text = MAIN.read_text(encoding="utf-8")
    assert "renderRoleCards(" in text, "renderThinkHeader must call renderRoleCards"
    assert "renderVoteChip" not in text, "renderVoteChip must be removed"
