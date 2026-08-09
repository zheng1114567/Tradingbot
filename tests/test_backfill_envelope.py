"""backfill_envelope 一次性补字段 — Sprint 0 / ADR-0030+0031 T5."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.backfill_envelope import backfill_one


def _write_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def test_backfill_envelope_adds_legacy_sidecar(tmp_path: Path):
    cache = tmp_path / "cache"
    cache.mkdir()
    f = cache / "sector_rotation_2026-08-10.json"
    _write_json(f, [{"sector": "半导体", "change_pct": 2.5}])

    result = backfill_one(f, dry_run=False)
    assert result["action"] == "envelope_only"
    meta_path = f.with_suffix(f.suffix + ".meta.json")
    assert meta_path.exists()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["envelope_version"] == "legacy"
    assert meta["legacy_unknown"] is True
    assert meta["raw_hash"] == ""
    assert meta["is_proxy"] is False


def test_backfill_proxy_renames_northbound_with_dragon_tiger(tmp_path: Path):
    cache = tmp_path / "cache"
    cache.mkdir()
    f = cache / "northbound_top10_2026-08-10.json"
    _write_json(f, [{"code": "000001.SZ", "net": 1e8, "_source": "dragon_tiger"}])

    result = backfill_one(f, dry_run=False)
    assert result["action"] == "rename+envelope"
    assert result["is_proxy"] == "True"
    expected = cache / "northbound_top10_2026-08-10_proxy.json"
    assert expected.exists()
    assert not f.exists()  # 已被改名
    meta = json.loads(expected.with_suffix(expected.suffix + ".meta.json").read_text(encoding="utf-8"))
    assert meta["is_proxy"] is True
    assert meta["proxy_reason"] == "dragon_tiger_proxy_for_northbound"


def test_backfill_northbound_without_dragon_tiger_not_renamed(tmp_path: Path):
    cache = tmp_path / "cache"
    cache.mkdir()
    f = cache / "northbound_top10_2026-08-10.json"
    _write_json(f, [{"code": "000001.SZ", "net": 1e8, "_source": "eastmoney"}])

    result = backfill_one(f, dry_run=False)
    assert result["action"] == "envelope_only"


def test_backfill_idempotent_on_enveloped_files(tmp_path: Path):
    cache = tmp_path / "cache"
    cache.mkdir()
    f = cache / "sector_rotation_2026-08-10.json"
    _write_json(f, [{"sector": "半导体"}])
    # 先跑一次
    backfill_one(f, dry_run=False)
    # 再跑一次 → 应跳过
    result = backfill_one(f, dry_run=False)
    assert result["action"] == "skip_enveloped"


def test_backfill_dry_run_writes_nothing(tmp_path: Path):
    cache = tmp_path / "cache"
    cache.mkdir()
    f = cache / "sector_rotation_2026-08-10.json"
    _write_json(f, [{"sector": "半导体"}])

    result = backfill_one(f, dry_run=True)
    assert result["action"] == "envelope_only"
    assert not (f.with_suffix(f.suffix + ".meta.json")).exists()


def test_backfill_invalid_json_skipped(tmp_path: Path):
    cache = tmp_path / "cache"
    cache.mkdir()
    f = cache / "broken.json"
    f.write_text("{not-json", encoding="utf-8")
    result = backfill_one(f, dry_run=False)
    assert result["action"] == "skip_invalid"