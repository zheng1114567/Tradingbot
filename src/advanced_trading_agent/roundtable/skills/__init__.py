"""Roundtable agent skills (ADR-0018).

5 个角色各有独立 skill 文件:
- market.py:    Market Agent   (资金面 5 步)
- event.py:     Event Agent    (事件链 5 步)
- analysis.py:  Analysis Agent (因子链 5 步)
- risk.py:      Risk Agent     (风控 3 步)
- moderator.py: Moderator      (整合 + 提问 + 裁定)

统一接口:
    from .roundtable.skills import get_skill
    market = get_skill("market")
    print(market.thinking_template)
"""
from __future__ import annotations

from .base import RoundtableSkill, require_skill_fields
from .market import MARKET_SKILL
from .event import EVENT_SKILL
from .analysis import ANALYSIS_SKILL
from .risk import RISK_SKILL
from .moderator import MODERATOR_SKILL


SKILLS: dict[str, RoundtableSkill] = {
    MARKET_SKILL.key: MARKET_SKILL,
    EVENT_SKILL.key: EVENT_SKILL,
    ANALYSIS_SKILL.key: ANALYSIS_SKILL,
    RISK_SKILL.key: RISK_SKILL,
    MODERATOR_SKILL.key: MODERATOR_SKILL,
}


_AGNOSTIC_KEYS = {
    "market": "market",
    "event": "event",
    "analysis": "analysis",
    "risk": "risk",
    "moderator": "moderator",
    # 别名 (AutoGen speaker name, lowercase after normalize)
    "market_agent": "market",
    "event_agent": "event",
    "analysis_agent": "analysis",
    "risk_agent": "risk",
    "system_moderator": "moderator",
}


def get_skill(agent_key: str) -> RoundtableSkill:
    """按 agent key 取 skill. 接受 display name 或 AutoGen speaker name.

    Args:
        agent_key: "market" / "Market_Agent" / "Event_Agent" 等

    Returns:
        RoundtableSkill 实例

    Raises:
        KeyError: 未知 agent key
    """
    normalized = (
        agent_key.strip()
        .lower()
        .replace(" ", "_")
        .replace("-", "_")
    )
    key = _AGNOSTIC_KEYS.get(normalized, normalized)
    if key not in SKILLS:
        raise KeyError(f"Unknown roundtable skill: {agent_key}")
    return SKILLS[key]


def list_skill_keys() -> tuple[str, ...]:
    """返回所有注册的 skill key (稳定顺序)."""
    return tuple(SKILLS.keys())


__all__ = [
    "RoundtableSkill",
    "require_skill_fields",
    "SKILLS",
    "get_skill",
    "list_skill_keys",
    "MARKET_SKILL",
    "EVENT_SKILL",
    "ANALYSIS_SKILL",
    "RISK_SKILL",
    "MODERATOR_SKILL",
]