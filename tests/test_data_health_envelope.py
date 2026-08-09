"""envelope_summary / data health envelope 字段 — Sprint 0 / ADR-0030+0031 T8."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from advanced_trading_agent.data_agent.envelope_summary import compute_envelope_summary


def _write_meta(parent: Path, name: str, meta: dict):
    sidecar = parent / (name + ".meta.json")
    sidecar.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def test_compute_envelope_summary_empty(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    # 用空 cache 根
    (tmp_path / "data/results/local_cache").mkdir(parents=True)
    (tmp_path / "data/cache").mkdir(parents=True)
    monkeypatch.setenv("ATA_RESULTS_DIR", str(tmp_path / "data/results"))
    monkeypatch.setenv("ATA_DATA_CACHE_DIR", str(tmp_path / "data/cache"))
    summary = compute_envelope_summary()
    assert summary["is_proxy_count"] == 0
    assert summary["legacy_unknown_count"] == 0
    assert summary["last_ingested_at"] is None


def test_compute_envelope_summary_counts_proxy_and_legacy(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cache = tmp_path / "data/results/local_cache"
    cache.mkdir(parents=True)
    monkeypatch.setenv("ATA_RESULTS_DIR", str(tmp_path / "data/results"))
    monkeypatch.setenv("ATA_DATA_CACHE_DIR", str(tmp_path / "data/cache"))

    # 1 个 proxy + 1 个 v1 + 1 个 legacy
    _write_meta(cache, "northbound_top10_2026-08-10.json", {
        "envelope_version": "v1",
        "method": "get_northbound_top10",
        "is_proxy": True,
        "proxy_reason": "dragon_tiger_proxy_for_northbound",
        "ingested_at": datetime(2026, 8, 10, 16, 0, 0).isoformat(),
    })
    _write_meta(cache, "sector_rotation_2026-08-10.json", {
        "envelope_version": "v1",
        "method": "get_sector_rotation",
        "is_proxy": False,
        "ingested_at": datetime(2026, 8, 10, 17, 0, 0).isoformat(),
    })
    _write_meta(cache, "old_news_2026-07-01.json", {
        "envelope_version": "legacy",
        "legacy_unknown": True,
        "ingested_at": datetime(2026, 7, 1, 12, 0, 0).isoformat(),
    })

    summary = compute_envelope_summary()
    assert summary["is_proxy_count"] == 1
    assert summary["legacy_unknown_count"] == 1
    assert summary["envelope_v1_count"] == 2
    assert summary["last_ingested_at"] == datetime(2026, 8, 10, 17, 0, 0).isoformat()
    assert len(summary["proxy_items"]) == 1
    assert summary["proxy_items"][0]["proxy_reason"] == "dragon_tiger_proxy_for_northbound"
    assert len(summary["legacy_items"]) == 1


def test_compute_envelope_summary_handles_corrupt_meta(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cache = tmp_path / "data/results/local_cache"
    cache.mkdir(parents=True)
    monkeypatch.setenv("ATA_RESULTS_DIR", str(tmp_path / "data/results"))

    # 损坏的 sidecar → 静默跳过
    (cache / "broken.meta.json").write_text("{not-json", encoding="utf-8")

    summary = compute_envelope_summary()
    assert summary["is_proxy_count"] == 0
    assert summary["legacy_unknown_count"] == 0