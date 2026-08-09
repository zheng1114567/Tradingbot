"""envelope_writer / proxy_filename — Sprint 0 / ADR-0030+0031 T4."""

from __future__ import annotations

import json
from pathlib import Path
from datetime import datetime

import pytest

from advanced_trading_agent.data_agent.envelope_writer import (
    proxy_filename,
    write_with_envelope,
)


def test_proxy_filename_appends_suffix(tmp_path):
    p = tmp_path / "northbound_top10_2026-08-10.json"
    assert proxy_filename(p).endswith("northbound_top10_2026-08-10_proxy.json")


def test_proxy_filename_no_double_suffix(tmp_path):
    p = tmp_path / "northbound_top10_2026-08-10_proxy.json"
    # 已经带 _proxy → 不再加（避免误伤）
    assert proxy_filename(p) == str(p)


def test_write_with_envelope_real_data(tmp_path):
    path = tmp_path / "northbound_top10_2026-08-10.json"
    records = [{"code": "000001.SZ", "net": 1000000.0}]

    main_path, meta_path = write_with_envelope(
        path=path,
        records=records,
        method="get_northbound_top10",
        source="akshare",
        source_endpoint="https://push2his.eastmoney.com/...",
        upstream_family="eastmoney_push2",
        as_of_date="2026-08-10",
        is_proxy=False,
        proxy_reason="",
    )

    assert main_path == path  # 不带 proxy 时文件名不变
    assert meta_path.exists()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["envelope_version"] == "v1"
    assert meta["is_proxy"] is False
    assert meta["method"] == "get_northbound_top10"
    assert meta["record_count"] == 1
    assert meta["raw_hash"] != ""


def test_write_with_envelope_proxy_data_renames(tmp_path):
    path = tmp_path / "northbound_top10_2026-08-10.json"
    records = [{"code": "000001.SZ", "_source": "dragon_tiger"}]

    main_path, meta_path = write_with_envelope(
        path=path,
        records=records,
        method="get_northbound_top10",
        source="akshare",
        source_endpoint="x",
        upstream_family="eastmoney_push2",
        as_of_date="2026-08-10",
        is_proxy=True,
        proxy_reason="dragon_tiger_proxy_for_northbound",
    )

    assert main_path.name == "northbound_top10_2026-08-10_proxy.json"
    assert meta_path.name == "northbound_top10_2026-08-10_proxy.json.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["is_proxy"] is True
    assert meta["proxy_reason"] == "dragon_tiger_proxy_for_northbound"
    assert meta["envelope_version"] == "v1"


def test_write_with_envelope_dict_payload(tmp_path):
    path = tmp_path / "sector_rotation_2026-08-10.json"
    payload = {"trade_date": "2026-08-10", "rankings": [{"sector": "半导体", "change_pct": 2.5}]}

    main_path, meta_path = write_with_envelope(
        path=path,
        records=payload,
        method="get_sector_rotation",
        source="eastmoney",
        source_endpoint="https://push2.eastmoney.com/...",
        upstream_family="eastmoney_push2",
        as_of_date="2026-08-10",
    )

    assert main_path.exists()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["record_count"] is None  # dict → 不计 record_count
    assert meta["raw_hash"] != ""