"""Static contract guards for current decision-logic architecture wording.

Historical ADRs/changelog entries may mention AutoGen/GraphFlow/RoundRobin.
These tests only guard current public docs and user-visible runtime labels.
"""

from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


PUBLIC_CURRENT_FILES = [
    ROOT / "AGENTS.md",
    ROOT / "README.md",
    ROOT / "pyproject.toml",
]

ACTIVE_LABEL_FILES = [
    ROOT / "src/advanced_trading_agent/web/console.py",
    ROOT / "src/advanced_trading_agent/web/static/chat.js",
    ROOT / "src/advanced_trading_agent/roundtable/market_hotspot.py",
    ROOT / "src/advanced_trading_agent/roundtable/skills/base.py",
]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_public_docs_describe_langgraph_supervisor_not_deleted_autogen() -> None:
    """Current entry docs must name the active LangGraph supervisor path."""
    combined = "\n".join(_read(path) for path in PUBLIC_CURRENT_FILES)

    assert "LangGraph supervisor" in combined
    assert "collect_round1" in combined
    assert "force_neutral" in combined
    assert "moderator_json_missing" in combined

    banned = (
        "AutoGen 圆桌",
        "GraphFlow 双轮",
        "pre_roundtable_evidence",
        "RoundRobin",
        "fallback result",
    )
    for term in banned:
        assert term not in combined, f"stale current-doc architecture term: {term}"


def test_active_user_visible_labels_use_langgraph_supervisor() -> None:
    """Runtime labels and active skill docs should not advertise deleted AutoGen path."""
    combined = "\n".join(_read(path) for path in ACTIVE_LABEL_FILES)

    assert "LangGraph supervisor" in combined
    assert "启动 LangGraph supervisor 圆桌" in combined
    assert "5 角色 · LangGraph" in combined

    banned = ("启动真 AutoGen", "5 角色 · AutoGen", "AutoGen GroupChat")
    for term in banned:
        assert term not in combined, f"stale active runtime label: {term}"
