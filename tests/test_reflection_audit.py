"""反思审计测试 — schema 校验 / 截断 / JSON 解析容错 / 路由层 / spec 注册."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from advanced_trading_agent.agents.reflection_audit import (
    ReflectionAuditError,
    ReflectionFinding,
    ReflectionReport,
    _extract_json,
    _truncate,
    run_reflection_audit,
)
from advanced_trading_agent.agents.specs import AGENT_SKILLS, require_full_v2_spec
from advanced_trading_agent.llm.response_cache import LLMResponseCache


# ── Pydantic schema 校验 ───────────────────────────────────────────


def test_report_rejects_missing_required_fields():
    with pytest.raises(Exception):
        ReflectionReport.model_validate({"summary": "x"})  # 缺 weakest_link


def test_report_accepts_minimal_valid():
    r = ReflectionReport(summary="x", weakest_link="y")
    assert r.summary == "x"
    assert r.weakest_link == "y"
    assert r.findings == []
    assert r.verification_checklist == []
    assert r.confidence == 0.5  # default


def test_report_confidence_clamped():
    r = ReflectionReport(summary="x", weakest_link="y", confidence=0.7)
    assert r.confidence == 0.7
    with pytest.raises(Exception):
        ReflectionReport(summary="x", weakest_link="y", confidence=1.5)
    with pytest.raises(Exception):
        ReflectionReport(summary="x", weakest_link="y", confidence=-0.1)


def test_finding_issue_type_default():
    f = ReflectionFinding(quote="q", issue="i", needs_data="d")
    assert f.issue_type == "unsupported"


def test_finding_explicit_issue_type():
    for t in ("unsupported", "overreach", "stale_data", "contradiction"):
        f = ReflectionFinding(quote="q", issue="i", needs_data="d", issue_type=t)
        assert f.issue_type == t


# ── 截断逻辑 ──────────────────────────────────────────────────────


def test_truncate_short_text():
    text, truncated = _truncate("hello world", max_chars=100)
    assert text == "hello world"
    assert truncated is False


def test_truncate_long_text():
    long = "x" * 7000
    text, truncated = _truncate(long, max_chars=6000)
    assert truncated is True
    assert "截断" in text
    assert len(text) <= 6100  # 6000 + 后缀 ≈ 6.05K


# ── JSON 解析容错 ─────────────────────────────────────────────────


def test_extract_json_pure_json():
    raw = json.dumps({"summary": "x", "weakest_link": "y"})
    out = _extract_json(raw)
    assert out == {"summary": "x", "weakest_link": "y"}


def test_extract_json_markdown_fence():
    raw = "```json\n" + json.dumps({"summary": "x", "weakest_link": "y"}) + "\n```"
    out = _extract_json(raw)
    assert out["summary"] == "x"


def test_extract_json_fallback_to_brace_substring():
    raw = (
        "好的, 这是审计结果: "
        + json.dumps({"summary": "x", "weakest_link": "y"})
        + " 完毕"
    )
    out = _extract_json(raw)
    assert out["summary"] == "x"


def test_extract_json_empty():
    with pytest.raises(ReflectionAuditError, match="空内容"):
        _extract_json("")


def test_extract_json_invalid():
    with pytest.raises(ReflectionAuditError, match="无法"):
        _extract_json("not json at all, no braces")


# ── run_reflection_audit 入口 ──────────────────────────────────────


def test_empty_text_raises_value_error():
    with pytest.raises(ValueError, match="empty"):
        run_reflection_audit("")


def test_whitespace_only_text_raises_value_error():
    with pytest.raises(ValueError, match="empty"):
        run_reflection_audit("   \n\t  ")


def test_run_with_mocked_llm_returns_report():
    LLMResponseCache.set_default(None)  # 隔离状态
    valid_response = {
        "summary": "护城河论据缺乏量化",
        "findings": [
            {
                "quote": "护城河深厚",
                "issue": "无对比与量化指标",
                "issue_type": "unsupported",
                "needs_data": "市占率 / 净利率对比",
            },
        ],
        "weakest_link": "护城河深厚",
        "verification_checklist": ["对比同业净利率"],
        "confidence": 0.85,
    }

    with patch(
        "advanced_trading_agent.llm.client.LLMClient.chat",
        return_value=json.dumps(valid_response),
    ) as mock_chat:
        report, meta = run_reflection_audit("板块景气度持续向上, 公司护城河深厚")

    assert isinstance(report, ReflectionReport)
    assert report.summary == "护城河论据缺乏量化"
    assert len(report.findings) == 1
    assert report.findings[0].issue_type == "unsupported"
    assert report.confidence == 0.85
    assert meta["truncated"] is False
    assert meta["cached"] is False
    assert mock_chat.call_count == 1


def test_run_truncates_long_input():
    LLMResponseCache.set_default(None)
    valid_response = {
        "summary": "ok",
        "weakest_link": "ok",
        "findings": [],
        "verification_checklist": [],
        "confidence": 0.5,
    }
    with patch(
        "advanced_trading_agent.llm.client.LLMClient.chat",
        return_value=json.dumps(valid_response),
    ):
        long_text = "x" * 7000
        report, meta = run_reflection_audit(long_text)

    assert meta["truncated"] is True
    assert meta["chars_in"] == 7000


def test_run_propagates_llm_failure():
    LLMResponseCache.set_default(None)
    with patch(
        "advanced_trading_agent.llm.client.LLMClient.chat",
        side_effect=RuntimeError("network down"),
    ):
        with pytest.raises(ReflectionAuditError, match="LLM 调用失败"):
            run_reflection_audit("一段分析文本")


def test_run_propagates_invalid_json():
    LLMResponseCache.set_default(None)
    with patch(
        "advanced_trading_agent.llm.client.LLMClient.chat",
        return_value="totally not json, sorry",
    ):
        with pytest.raises(ReflectionAuditError, match="无法"):
            run_reflection_audit("一段分析文本")


def test_run_propagates_schema_validation_error():
    LLMResponseCache.set_default(None)
    bad_response = {"summary": "x"}  # 缺 weakest_link
    with patch(
        "advanced_trading_agent.llm.client.LLMClient.chat",
        return_value=json.dumps(bad_response),
    ):
        with pytest.raises(ReflectionAuditError, match="schema 校验失败"):
            run_reflection_audit("一段分析文本")


# ── Spec 注册 (§3.3 规约) ──────────────────────────────────────────


def test_reflection_audit_spec_registered():
    assert "reflection_audit" in AGENT_SKILLS
    spec = AGENT_SKILLS["reflection_audit"]
    assert spec.display_name == "Reflection Audit"
    assert spec.version == "1.0.0"


def test_reflection_audit_spec_has_all_v2_sections():
    spec = AGENT_SKILLS["reflection_audit"]
    missing = require_full_v2_spec(spec)
    assert missing == [], f"missing v2 sections: {missing}"


def test_reflection_audit_spec_has_reject_phrases():
    spec = AGENT_SKILLS["reflection_audit"]
    assert "建议买入" in spec.reject_phrases
    assert "目标价" in spec.reject_phrases


# ── Web 路由 ──────────────────────────────────────────────────────


@pytest.fixture
def client():
    from advanced_trading_agent.web.console import app

    return TestClient(app)


def test_audit_endpoint_rejects_too_short_text(client):
    r = client.post(
        "/api/v1/reflection/audit",
        json={"text": "short"},  # < min_length=10
    )
    assert r.status_code in (400, 422)


def test_audit_endpoint_accepts_valid_text(client):
    """Mock 整个 LLMClient, 验证 HTTP envelope."""
    valid = {
        "summary": "护城河论据缺乏量化",
        "findings": [
            {
                "quote": "护城河深厚",
                "issue": "无对比",
                "issue_type": "unsupported",
                "needs_data": "市占率",
            }
        ],
        "weakest_link": "护城河深厚",
        "verification_checklist": ["对比同业"],
        "confidence": 0.85,
    }

    with patch(
        "advanced_trading_agent.llm.client.LLMClient.chat",
        return_value=json.dumps(valid),
    ):
        LLMResponseCache.set_default(None)
        r = client.post(
            "/api/v1/reflection/audit",
            json={
                "text": "板块景气度持续向上, 公司护城河深厚 — 这段分析有几个问题需要挑刺"
            },
        )

    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["data"]["report"]["summary"] == "护城河论据缺乏量化"
    assert body["data"]["report"]["confidence"] == 0.85
    assert body["data"]["latency_ms"] >= 0
    assert body["data"]["truncated"] is False
    assert body["data"]["chars_in"] > 10


def test_audit_endpoint_returns_400_on_empty(client):
    """min_length=10 检查由 Pydantic 完成 → 422; 这条验证全程空白 (走过 min_length 但 ValueError) → 400."""
    r = client.post(
        "/api/v1/reflection/audit", json={"text": "          "}
    )  # 10 空格, 过 min_length, 业务层判空
    assert r.status_code == 400


def test_audit_endpoint_returns_422_on_too_short(client):
    """Pydantic min_length=10 → 422."""
    r = client.post("/api/v1/reflection/audit", json={"text": "abc"})
    assert r.status_code == 422


def test_audit_endpoint_returns_502_on_llm_failure(client):
    with patch(
        "advanced_trading_agent.llm.client.LLMClient.chat",
        side_effect=RuntimeError("provider down"),
    ):
        LLMResponseCache.set_default(None)
        r = client.post(
            "/api/v1/reflection/audit",
            json={"text": "这是一段要审计的分析文本内容"},
        )
    assert r.status_code == 502


def test_audit_endpoint_is_in_rt_rate_limit_family(client):
    """/api/v1/reflection/audit 应该走 _RT_PATHS, 即 rt family 限流."""
    from advanced_trading_agent.web.security import _RT_PATHS

    assert "/api/v1/reflection/audit" in _RT_PATHS
