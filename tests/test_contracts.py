"""Data access contract 单元测试。"""

from __future__ import annotations

import pytest

from advanced_trading_agent.data_agent.contracts import (
    ContractValidationError,
    validate_and_normalize,
    validation_enabled,
)


def test_akshare_daily_passthrough_normalized():
    rows = [
        {
            "trade_date": "2026-08-05",
            "code": "600519.SH",
            "close": "10.5",
            "volume": 100,
        }
    ]
    out = validate_and_normalize("get_daily", "akshare", rows)
    assert out[0]["trade_date"] == "2026-08-05"
    assert out[0]["close"] == 10.5  # 数值 coercion


def test_baostock_alias_and_string_normalized():
    rows = [{"date": "2026-08-05", "code": "600519.SH", "pctChg": "2.5", "turn": "1.2"}]
    out = validate_and_normalize("get_daily", "baostock", rows)
    assert out[0]["trade_date"] == "2026-08-05"
    assert out[0]["pct_chg"] == 2.5
    assert out[0]["turnover_rate"] == 1.2


def test_missing_required_title_raises():
    with pytest.raises(ContractValidationError):
        validate_and_normalize("get_news", "cls", [{"code": "600519.SH"}])


def test_non_dict_record_raises():
    with pytest.raises(ContractValidationError):
        validate_and_normalize("get_sector", "efinance", ["not-a-dict"])


def test_efinance_sector_missing_optional_fields_ok():
    rows = [{"sector_name": "半导体", "change_pct": 5.5}]
    out = validate_and_normalize("get_sector", "efinance", rows)
    assert out[0]["sector_name"] == "半导体"
    assert out[0]["sector_code"] == ""  # 可选字段默认


def test_empty_list_passthrough():
    assert validate_and_normalize("get_news", "eastmoney", []) == []


def test_unregistered_method_passthrough():
    rows = [{"whatever": 1}]
    assert validate_and_normalize("get_snapshot", "tencent", rows) is rows


def test_extra_fields_preserved():
    rows = [{"title": "x", "sector_name": "半导体", "extra_key": "keep-me"}]
    out = validate_and_normalize("get_news", "cls", rows)
    assert out[0]["extra_key"] == "keep-me"  # extra="allow" 保留下游字段


def test_limit_up_tiers_stocks_validated():
    data = {
        "first_board": 18,
        "second_board": 4,
        "stocks": [{"code": "300750.SZ", "name": "宁德时代", "board_count": 2}],
    }
    out = validate_and_normalize("get_limit_up_tiers", "akshare", data)
    assert out["stocks"][0]["code"] == "300750.SZ"
    assert out["stocks"][0]["board_count"] == 2


def test_validation_disabled_escape_hatch(monkeypatch):
    monkeypatch.setenv("ATA_CONTRACT_VALIDATION", "0")
    assert validation_enabled() is False
    rows = [{"code": "600519.SH"}]  # 缺 title, 但逃生开关关闭 → 透传
    out = validate_and_normalize("get_news", "cls", rows)
    assert out == rows
    monkeypatch.delenv("ATA_CONTRACT_VALIDATION")
