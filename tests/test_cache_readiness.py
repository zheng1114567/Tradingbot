from __future__ import annotations

import json

from advanced_trading_agent.data_agent.cache_readiness import (
    build_local_cache_readiness,
)


def test_local_cache_readiness_reports_ready_when_required_files_exist(tmp_path):
    cache_dir = tmp_path / "local_cache"
    daily_dir = cache_dir / "daily"
    daily_dir.mkdir(parents=True)
    for name in [
        "board_index.json",
        "sector_ranking_2026-07-10.json",
        "sector_cache_2026-07-10.json",
        "limit_up_2026-07-10.json",
        "dragon_tiger_2026-07-10.json",
        "northbound_top10_2026-07-10.json",
        "risk_2026-07-10.json",
        "short_term_signals_2026-07-10.json",
    ]:
        (cache_dir / name).write_text(json.dumps([{"ok": True}]), encoding="utf-8")

    daily_a = daily_dir / "000001_SZ.parquet"
    daily_b = daily_dir / "300750_SZ.parquet"
    daily_a.write_bytes(b"placeholder")
    daily_b.write_bytes(b"placeholder")
    manifest = {
        "entries": {
            "daily:000001.SZ:1d": {
                "kind": "daily",
                "path": str(daily_a),
                "start_date": "2026-07-01",
                "end_date": "2026-07-10",
            },
            "daily:300750.SZ:1d": {
                "kind": "daily",
                "path": str(daily_b),
                "start_date": "2026-07-10",
                "end_date": "2026-07-10",
            },
        }
    }
    (cache_dir / "cache_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )

    result = build_local_cache_readiness(
        "2026-07-10", output_dir=tmp_path, min_daily_files=2
    )

    assert result["status"] == "ready"
    assert result["score"] == 100
    assert result["required_ok"] == result["required_count"]
    assert result["missing_required"] == []
    assert any(
        item["id"] == "daily_manifest" and item["count"] == 2
        for item in result["items"]
    )


def test_local_cache_readiness_flags_missing_required_cache(tmp_path):
    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    (cache_dir / "board_index.json").write_text(
        json.dumps([{"sector": "半导体"}]), encoding="utf-8"
    )

    result = build_local_cache_readiness(
        "2026-07-10", output_dir=tmp_path, min_daily_files=1
    )

    assert result["status"] == "missing_required"
    assert "sector_ranking" in result["missing_required"]
    assert "daily_manifest" in result["missing_required"]
    assert result["score"] < 50
    assert result["remediation"][0]["level"] == "err"


def test_local_cache_readiness_does_not_count_missing_manifest_file(tmp_path):
    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    for name in [
        "board_index.json",
        "sector_ranking_2026-07-10.json",
        "limit_up_2026-07-10.json",
        "dragon_tiger_2026-07-10.json",
        "northbound_top10_2026-07-10.json",
        "risk_2026-07-10.json",
    ]:
        (cache_dir / name).write_text(json.dumps([{"ok": True}]), encoding="utf-8")
    manifest = {
        "entries": {
            "daily:000001.SZ:1d": {
                "kind": "daily",
                "path": "daily/000001_SZ.parquet",
                "start_date": "2026-07-01",
                "end_date": "2026-07-10",
            }
        }
    }
    (cache_dir / "cache_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )

    result = build_local_cache_readiness(
        "2026-07-10", output_dir=tmp_path, min_daily_files=1
    )

    assert result["status"] == "missing_required"
    assert "daily_manifest" in result["missing_required"]
    daily = next(item for item in result["items"] if item["id"] == "daily_manifest")
    assert daily["count"] == 0


def test_local_cache_readiness_counts_project_relative_manifest_paths(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    output_dir = tmp_path / "data" / "results"
    cache_dir = output_dir / "local_cache"
    daily_dir = cache_dir / "daily"
    daily_dir.mkdir(parents=True)
    for name in [
        "board_index.json",
        "sector_ranking_2026-07-10.json",
        "limit_up_2026-07-10.json",
        "dragon_tiger_2026-07-10.json",
        "northbound_top10_2026-07-10.json",
        "risk_2026-07-10.json",
    ]:
        (cache_dir / name).write_text(json.dumps([{"ok": True}]), encoding="utf-8")

    (daily_dir / "000001_SZ.parquet").write_bytes(b"placeholder")
    manifest = {
        "entries": {
            "daily:000001.SZ:1d": {
                "kind": "daily",
                "path": "data\\results\\local_cache\\daily\\000001_SZ.parquet",
                "start_date": "2026-07-01",
                "end_date": "2026-07-10",
            }
        }
    }
    (cache_dir / "cache_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )

    result = build_local_cache_readiness(
        "2026-07-10", output_dir=output_dir, min_daily_files=1
    )

    assert result["status"] == "ready"
    daily = next(item for item in result["items"] if item["id"] == "daily_manifest")
    assert daily["count"] == 1
