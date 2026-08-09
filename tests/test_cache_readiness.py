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
        "market_breadth_2026-07-10.json",
        "limit_up_2026-07-10.json",
        "dragon_tiger_2026-07-10.json",
        "northbound_top10_2026-07-10.json",
        "risk_2026-07-10.json",
        "short_term_signals_2026-07-10.json",
    ]:
        (cache_dir / name).write_text(json.dumps([{"ok": True}]), encoding="utf-8")
    # 2026-08-12 (P1-2): etf_spot 是 required 检查项 (Risk 流动性硬输入)
    (cache_dir / "etf").mkdir()
    (cache_dir / "etf" / "etf_spot_2026-07-10.json").write_text(
        json.dumps([{"code": "512480.SH", "amount": 1e7}]), encoding="utf-8"
    )

    # 2026-08-08: daily_manifest 改为统计 daily/*.parquet 真实覆盖 (不再读
    # manifest 子集), 测试需写有效 parquet (含覆盖目标日的 trade_date)。
    import pandas as pd

    def _write_daily(path, dates):
        df = pd.DataFrame(
            {
                "ticker": "000001.SZ",
                "trade_date": pd.to_datetime(dates),
                "open": [10.0] * len(dates),
                "high": [10.5] * len(dates),
                "low": [9.5] * len(dates),
                "close": [10.0] * len(dates),
                "volume": [1000.0] * len(dates),
                "amount": [10000.0] * len(dates),
            }
        )
        df.to_parquet(path, index=False)

    daily_a = daily_dir / "000001_SZ.parquet"
    daily_b = daily_dir / "300750_SZ.parquet"
    _write_daily(daily_a, ["2026-07-01", "2026-07-10"])
    _write_daily(daily_b, ["2026-07-09", "2026-07-10"])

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
        "market_breadth_2026-07-10.json",
        "limit_up_2026-07-10.json",
        "dragon_tiger_2026-07-10.json",
        "northbound_top10_2026-07-10.json",
        "risk_2026-07-10.json",
    ]:
        (cache_dir / name).write_text(json.dumps([{"ok": True}]), encoding="utf-8")
    (cache_dir / "etf").mkdir()
    (cache_dir / "etf" / "etf_spot_2026-07-10.json").write_text(
        json.dumps([{"code": "512480.SH"}]), encoding="utf-8"
    )

    (daily_dir / "000001_SZ.parquet").write_bytes(b"placeholder")
    # 2026-08-08: daily_manifest 统计 daily/*.parquet 真实覆盖 (不再读
    # manifest 子集), 需写有效 parquet (含覆盖目标日的 trade_date)。
    import pandas as pd

    df = pd.DataFrame(
        {
            "ticker": "000001.SZ",
            "trade_date": pd.to_datetime(["2026-07-09", "2026-07-10"]),
            "open": [10.0, 10.0],
            "high": [10.5, 10.5],
            "low": [9.5, 9.5],
            "close": [10.0, 10.0],
            "volume": [1000.0, 1000.0],
            "amount": [10000.0, 10000.0],
        }
    )
    df.to_parquet(daily_dir / "000001_SZ.parquet", index=False)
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
