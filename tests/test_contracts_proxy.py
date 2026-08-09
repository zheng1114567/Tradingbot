"""contracts.py BaseEnvelopeFields mixin + 3 新 canonical schema — Sprint 0 / ADR-0030+0031."""

from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError

from advanced_trading_agent.data_agent.contracts import (
    BaseEnvelopeFields,
    CapitalFlowRecord,
    DailyBarRecord,
    NewsRecord,
    RiskStatusRecord,
    SectorRecord,
    ValuationRecord,
    validate_and_normalize,
)


def test_base_envelope_mixin_fields_default_false():
    """每个 canonical schema 都继承 envelope 字段，默认 is_proxy=False、raw_hash=""。"""
    rec = DailyBarRecord(trade_date="2026-08-10")
    assert rec.is_proxy is False
    assert rec.proxy_reason == ""
    assert rec.source == ""
    assert rec.raw_hash == ""
    assert rec.envelope_version == "v1"


def test_base_envelope_mixin_round_trip():
    rec = DailyBarRecord(
        trade_date="2026-08-10",
        code="000001.SZ",
        close=10.0,
        is_proxy=True,
        proxy_reason="akshare_uses_eastmoney_upstream",
        source="akshare",
        source_endpoint="https://push2his.eastmoney.com/api/qt/stock/kline/get",
        ingested_at=datetime(2026, 8, 10, 16, 0, 0),
        raw_hash="abc123",
        quality_flags=("proxy", "missing_primary"),
    )
    d = rec.model_dump()
    rec2 = DailyBarRecord.model_validate(d)
    assert rec2.is_proxy is True
    assert rec2.proxy_reason == "akshare_uses_eastmoney_upstream"
    assert "proxy" in rec2.quality_flags


def test_capital_flow_record_required_fields():
    rec = CapitalFlowRecord(
        code="000001.SZ", trade_date="2026-08-10",
        net_main=1e8, net_huge=2e7, net_big=3e7, net_medium=2e7, net_small=3e7,
        window="1d",
    )
    assert rec.net_main == 1e8
    assert rec.window == "1d"
    assert rec.is_proxy is False


def test_capital_flow_record_missing_required():
    # code + trade_date 必填, 缺 trade_date 应 ValidationError
    with pytest.raises(ValidationError):
        CapitalFlowRecord(code="000001.SZ")


def test_risk_status_record_kinds():
    for kind in ("st", "suspended", "delisting", "limit_up", "limit_down"):
        rec = RiskStatusRecord(kind=kind, code="000001.SZ", as_of_date="2026-08-10")
        assert rec.kind == kind


def test_valuation_record_required_fields():
    rec = ValuationRecord(
        code="000001.SZ", trade_date="2026-08-10",
        pe_ttm=10.5, pb=1.2, ps_ttm=2.3,
    )
    assert rec.pe_ttm == 10.5
    assert rec.pb == 1.2


def test_validate_and_normalize_keeps_envelope_fields():
    """validate_and_normalize 不剥 envelope 字段。"""
    raw = {
        "trade_date": "2026-08-10",
        "code": "000001.SZ",
        "close": 10.0,
        "is_proxy": True,
        "proxy_reason": "akshare_uses_eastmoney_upstream",
        "source": "akshare",
    }
    out = validate_and_normalize("get_daily", "akshare", [raw])
    assert out[0]["is_proxy"] is True
    assert out[0]["proxy_reason"] == "akshare_uses_eastmoney_upstream"


def test_news_record_also_inherits_envelope():
    rec = NewsRecord(
        title="测试新闻",
        source="cls",
        source_endpoint="https://www.cls.cn/...",
        is_proxy=False,
    )
    assert rec.envelope_version == "v1"


def test_sector_record_also_inherits_envelope():
    rec = SectorRecord(
        sector_name="半导体",
        source="eastmoney",
        source_endpoint="https://push2.eastmoney.com/...",
    )
    assert rec.envelope_version == "v1"