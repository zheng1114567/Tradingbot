"""Tests for Moderator final verdict text (2026-08-08 长报告双格式).

Moderator 终裁改为"长报告 + 末尾 ```json``` 机读块"(ADR-0018 §2.5 双格式),
此前纯 JSON 把 LLM 完整论述压成 ≤60 字 summary, 用户最终报告只剩模板。

Covers:
* ``_build_verdict_text`` 剥离围栏 JSON → 长报告正文进 "## Auditor 总结"
* 纯 JSON (无围栏) 兜底 → 取 summary/verdict 字段
* Auditor 消息缺失 → 模板 + 免责声明 (不崩溃)
* ``_build_moderator_contract`` 保留机器终止信号字段 (smoke.ps1 断言依赖)
"""

from __future__ import annotations

from advanced_trading_agent.roundtable.market_hotspot import (
    DISCLAIMER,
    MarketHotspotRoundtable,
)


def _rt() -> MarketHotspotRoundtable:
    return MarketHotspotRoundtable()


def _auditor_msg(content: str) -> list[dict]:
    return [{"type": "TextMessage", "source": "Auditor_Agent", "content": content}]


def test_verdict_text_includes_long_report_not_template():
    # 双通道 (2026-08-08): 报告消息是纯长文本 (无 JSON),
    # 结构化 JSON 在独立的 Auditor 消息里 (第二条)。
    report = (
        "综合 4 位观点: Market 评分 1.3(资金+4269万未传导, [ev_sector_001]), "
        "Analysis 动量 2.6/拥挤度 high([ev_analysis_002]), "
        "Event 事件链 indirect([ev_news_sector_001]), Risk neutral(估值缺失)。"
        "证券板块今日动量弱、宽度为 0, 建议回避。不构成交易建议。"
    )
    structured = (
        '{"summary": "证券动量弱", "verdict": "回避。不构成交易建议。", '
        '"final_decision": "REJECT", "pressure": "neutral", "etf_recommendations": []}'
    )
    msg = [
        {"type": "TextMessage", "source": "Auditor_Agent", "content": report},
        {"type": "TextMessage", "source": "Auditor_Agent", "content": structured},
    ]
    text = _rt()._build_verdict_text([], msg)
    assert "## Auditor 总结" in text
    assert "Market 评分 1.3" in text  # 长报告正文进报告
    assert "ev_sector_001" in text  # 证据 ID 保留
    assert "final_decision" not in text  # 结构化 JSON 消息被跳过, 不泄露机读部分
    assert DISCLAIMER in text


def test_verdict_text_falls_back_to_summary_for_pure_json():
    # 只有结构化 JSON 消息 (无长报告) → 兜底取 summary 字段
    msg = _auditor_msg(
        '{"summary": "证券板块动量弱、宽度为0", '
        '"final_decision": "REJECT", "pressure": "neutral", "etf_recommendations": []}'
    )
    text = _rt()._build_verdict_text([], msg)
    assert "## Auditor 总结" in text
    assert "证券板块动量弱" in text
    assert "final_decision" not in text


def test_verdict_text_no_auditor_message_still_has_template():
    text = _rt()._build_verdict_text([], [])
    assert "本次未达成有效推荐" in text
    assert DISCLAIMER in text


def test_verdict_text_with_recommendations():
    from advanced_trading_agent.roundtable.market_hotspot import ETFRecommendation

    rec = ETFRecommendation(code="513090.SH", name="证券ETF", reason="测试")
    msg = _auditor_msg("看好证券板块。不构成交易建议。")
    text = _rt()._build_verdict_text([rec], msg)
    assert "513090.SH 证券ETF" in text
    assert "## Auditor 总结" in text


def test_moderator_contract_keeps_machine_fields():
    contract = _rt()._build_moderator_contract()
    # 长报告 contract: 要求引用数字/ev ID/矛盾, JSON 由结构化通道负责
    assert "完整论述" in contract
    assert "ev 证据 ID" in contract
    assert "不要输出 JSON" in contract
    # 机读字段由 ModeratorFinalVerdict schema 保证
    from advanced_trading_agent.roundtable.schemas import ModeratorFinalVerdict

    for f in ("summary", "verdict", "final_decision", "pressure", "etf_recommendations"):
        assert f in ModeratorFinalVerdict.model_fields
