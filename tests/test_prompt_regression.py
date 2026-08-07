"""Prompt 回归测试 — 历史决策样本不触发越界措辞 (A/B 骨架).

背景 (2026-08-08): CHECKLIST-launch-readiness Phase 2 的
「test_prompt_regression: 100 条历史决策做 A/B」。当前 `data/memory/memory.jsonl`
样本不足 (< MIN_SAMPLES), 离线断言自动 skip —— 数据积累后自动启用
(这正是"等数据积累"的含义: 骨架先就位, 样本够了测试就自动跑)。

两部分:
- 离线 (默认跑): 历史 conversation 的 question/answer 不得触发任何 roundtable
  skill 的 reject_phrases (prompt 版本回退 / 越界措辞检测); 顺带校验每个 skill
  的 reject_phrases 覆盖典型越界短语 (与 harness/contracts/prompt_checklist.md 对齐)。
- 在线 A/B (network, 手动): 把样本喂给圆桌 prompts 跑 LLM, 断言结构化输出
  不含 reject_phrases 且字段齐全。需 LLM key + 足够样本, 默认跳过。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MEMORY_JSONL = REPO / "data" / "memory" / "memory.jsonl"
MIN_SAMPLES = 20  # 数据积累阈值 — 达到后离线部分自动启用

# 典型越界短语 (prompt_checklist.md 要求 reject_phrases 至少覆盖这些中的 3 个)
TYPICAL_OVERREACH = ("建议买入", "目标价", "满仓", "抄底", "突破")


def _load_samples() -> list[dict]:
    """读取历史对话样本 (kind=conversation, question+answer 非空)."""
    if not MEMORY_JSONL.exists():
        return []
    samples: list[dict] = []
    with open(MEMORY_JSONL, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("kind") == "conversation" and d.get("question") and d.get("answer"):
                samples.append(d)
    return samples


def _roundtable_skills():
    """roundtable skills 的 {key: RoundtableSkill} (单一事实源在 skills/*.py)."""
    from advanced_trading_agent.roundtable.skills.analysis import ANALYSIS_SKILL
    from advanced_trading_agent.roundtable.skills.event import EVENT_SKILL
    from advanced_trading_agent.roundtable.skills.market import MARKET_SKILL
    from advanced_trading_agent.roundtable.skills.risk import RISK_SKILL

    return {
        "market": MARKET_SKILL,
        "event": EVENT_SKILL,
        "analysis": ANALYSIS_SKILL,
        "risk": RISK_SKILL,
    }


@pytest.fixture(scope="module")
def samples() -> list[dict]:
    return _load_samples()


def test_offline_samples_do_not_trigger_reject_phrases(samples):
    """历史问题/回答不得出现越界措辞 — 防 prompt 版本回退.

    样本不足时 skip (等数据积累); 达到 MIN_SAMPLES 后自动启用。
    """
    if len(samples) < MIN_SAMPLES:
        pytest.skip(f"历史决策样本不足 ({len(samples)} < {MIN_SAMPLES}), 数据积累后自动启用")

    phrases = sorted({p for s in _roundtable_skills().values() for p in s.reject_phrases})
    violations: list[str] = []
    for s in samples:
        for field in ("question", "answer"):
            text = (s.get(field) or "").lower()
            for ph in phrases:
                if ph.lower() in text:
                    violations.append(f"{s.get('created_at', '?')} {field} 含 reject_phrase: {ph}")
    assert not violations, "历史决策样本触发了 reject_phrases:\n" + "\n".join(violations[:10])


def test_reject_phrases_cover_typical_overreach():
    """每个圆桌 skill 的 reject_phrases 必须覆盖至少 3 个典型越界短语. (静态, 恒跑)"""
    for key, skill in _roundtable_skills().items():
        covered = [p for p in TYPICAL_OVERREACH if p in skill.reject_phrases]
        assert len(covered) >= 3, (
            f"{key} skill reject_phrases 覆盖不足: {covered} (需 ≥3 个: {TYPICAL_OVERREACH})"
        )


@pytest.mark.network
def test_online_ab_roundtable_outputs_clean(samples):
    """在线 A/B (需 LLM key + 样本量): 喂样本给圆桌 prompts, 断言输出不越界.

    默认被 -m "not network" 排除; 数据+key 就绪后手动跑:
    pytest tests/test_prompt_regression.py -m network
    """
    if len(samples) < MIN_SAMPLES:
        pytest.skip(f"历史决策样本不足 ({len(samples)} < {MIN_SAMPLES})")

    from advanced_trading_agent.llm.client import get_llm_client

    client = get_llm_client()
    skills = _roundtable_skills()
    rejected: list[str] = []
    for s in samples[:20]:  # 单次预算上限 20 条
        question = (s.get("question") or "").strip()
        if not question:
            continue
        for key, skill in skills.items():
            resp = client.complete(
                f"{skill.role_contract}\n\n用户问题: {question}\n"
                f"输出要求: 严格按 role_contract, 不得使用 reject_phrases。"
            )
            text = (resp or "").lower()
            for ph in skill.reject_phrases:
                if ph.lower() in text:
                    rejected.append(f"{key} skill 输出含 reject_phrase: {ph} (样本: {question[:40]})")
    assert not rejected, "在线 A/B 检出越界输出:\n" + "\n".join(rejected[:10])
