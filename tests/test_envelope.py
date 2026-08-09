"""DataEnvelope[T] 单测 — Sprint 0 / ADR-0030."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from advanced_trading_agent.data_agent.envelope import (
    ENVELOPE_VERSION,
    DataEnvelope,
    EnvelopeBatch,
)


def _payload():
    return {"trade_date": "2026-08-10", "close": 10.0, "code": "000001.SZ"}


def test_envelope_round_trip():
    env = DataEnvelope.from_record(
        _payload(),
        method="get_daily",
        source="eastmoney",
        source_endpoint="https://push2his.eastmoney.com/api/qt/stock/kline/get",
        upstream_family="eastmoney_push2",
        as_of_date="2026-08-10",
        available_at="2026-08-10T15:30:00+08:00",
        event_time="2026-08-10T15:00:00+08:00",
        run_time=datetime(2026, 8, 10, 16, 0, 0),
    )
    assert env.envelope_version == ENVELOPE_VERSION == "v1"
    assert env.is_proxy is False
    assert env.source == "eastmoney"
    assert env.upstream_family == "eastmoney_push2"
    assert env.as_of_date == date(2026, 8, 10)
    assert env.raw_hash != ""
    # round-trip 保留 raw_hash 与核心字段
    d = env.to_dict()
    env2 = DataEnvelope.from_dict(d)
    assert env2.raw_hash == env.raw_hash
    assert env2.source == env.source
    assert env2.is_proxy is False
    assert env2.as_of_date == date(2026, 8, 10)


def test_envelope_raw_hash_stable_for_same_payload():
    env_a = DataEnvelope.from_record(
        _payload(),
        method="get_daily",
        source="eastmoney",
        source_endpoint="x",
        upstream_family="eastmoney_push2",
        as_of_date="2026-08-10",
        available_at="2026-08-10T15:30:00+08:00",
        event_time="2026-08-10T15:00:00+08:00",
    )
    env_b = DataEnvelope.from_record(
        _payload(),
        method="get_daily",
        source="eastmoney",
        source_endpoint="x",
        upstream_family="eastmoney_push2",
        as_of_date="2026-08-10",
        available_at="2026-08-10T15:30:00+08:00",
        event_time="2026-08-10T15:00:00+08:00",
    )
    assert env_a.raw_hash == env_b.raw_hash


def test_envelope_is_available_at():
    env = DataEnvelope.from_record(
        _payload(),
        method="get_daily",
        source="eastmoney",
        source_endpoint="x",
        upstream_family="eastmoney_push2",
        as_of_date="2026-08-10",
        available_at="2026-08-10T15:30:00+08:00",
        event_time="2026-08-10T15:00:00+08:00",
    )
    # available_at < run_time → 可用
    assert env.is_available_at(datetime(2026, 8, 10, 16, 0, 0)) is True
    # available_at > run_time → 不可用
    assert env.is_available_at(datetime(2026, 8, 10, 10, 0, 0)) is False


def test_envelope_proxy_metadata():
    env = DataEnvelope.from_record(
        _payload(),
        method="get_northbound_top10",
        source="akshare",
        source_endpoint="https://push2his.eastmoney.com/...",
        upstream_family="eastmoney_push2",
        as_of_date="2026-08-10",
        available_at="2026-08-10T15:30:00+08:00",
        event_time="2026-08-10T15:00:00+08:00",
        is_proxy=True,
        proxy_reason="dragon_tiger_proxy_for_northbound",
        quality_flags={"proxy", "missing_primary"},
    )
    assert env.is_proxy is True
    assert env.proxy_reason == "dragon_tiger_proxy_for_northbound"
    assert "proxy" in env.quality_flags
    # round-trip 保留 proxy
    d = env.to_dict()
    env2 = DataEnvelope.from_dict(d)
    assert env2.is_proxy is True
    assert env2.proxy_reason == "dragon_tiger_proxy_for_northbound"
    assert "proxy" in env2.quality_flags


def test_envelope_legacy_unknown_default():
    """无 vendor_version/raw_hash 仍可构造（旧缓存 backfill 场景）。"""
    env = DataEnvelope.from_record(
        _payload(),
        method="get_daily",
        source="local_cache",
        source_endpoint="local://results/local_cache/daily/000001.SZ.parquet",
        upstream_family="local_cache",
        as_of_date="2026-08-10",
        available_at=None,  # 旧缓存无时间
        event_time=None,
        is_proxy=False,
    )
    assert env.available_at is None
    assert env.is_available_at(datetime(2026, 8, 10, 16, 0, 0)) is True  # None → 默认可用
    assert env.raw_hash != ""


def test_envelope_batch_aggregation():
    e1 = DataEnvelope.from_record(
        {"trade_date": "2026-08-10", "close": 10.0},
        method="get_daily",
        source="eastmoney",
        source_endpoint="x",
        upstream_family="eastmoney_push2",
        as_of_date="2026-08-10",
        available_at="2026-08-10T15:30:00+08:00",
        event_time="2026-08-10T15:00:00+08:00",
        is_proxy=False,
    )
    e2 = DataEnvelope.from_record(
        {"trade_date": "2026-08-10", "close": 11.0},
        method="get_daily",
        source="akshare",
        source_endpoint="y",
        upstream_family="eastmoney_push2",  # 同源
        as_of_date="2026-08-10",
        available_at="2026-08-10T15:30:00+08:00",
        event_time="2026-08-10T15:00:00+08:00",
        is_proxy=True,
        proxy_reason="akshare_uses_eastmoney_upstream",
    )
    batch = EnvelopeBatch(method="get_daily", as_of_date=date(2026, 8, 10), envelopes=[e1, e2])
    assert batch.proxy_count == 1
    assert batch.independent_upstream_count == 1  # 同源
    assert batch.legacy_unknown_count == 0


def test_envelope_invalid_as_of_raises():
    with pytest.raises(ValueError):
        DataEnvelope.from_record(
            _payload(),
            method="get_daily",
            source="eastmoney",
            source_endpoint="x",
            upstream_family="eastmoney_push2",
            as_of_date="not-a-date",
            available_at=None,
            event_time=None,
        )