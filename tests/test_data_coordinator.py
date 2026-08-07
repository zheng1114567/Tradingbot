"""DataCoordinator 单元测试 — 全部 mock 刷新原语, 禁真网络。"""

from __future__ import annotations

import os
import threading
import time

import pytest

from advanced_trading_agent.data_agent.data_coordinator import (
    ARTIFACT_POLICY,
    DataCoordinator,
    market_hotspot_needs,
    ticker_needs,
)

TD = "2026-08-05"


@pytest.fixture(autouse=True)
def _session(monkeypatch):
    """默认按交易日测试; 非交易日测试自行覆盖。"""
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.data_coordinator.is_market_session",
        lambda *a, **k: True,
    )
    # Reset module-level flight state to prevent cross-test contamination.
    from advanced_trading_agent.data_agent import data_coordinator as dc

    with dc._FLIGHT_LOCK:
        dc._REFRESH_FLIGHT.clear()
    yield
    with dc._FLIGHT_LOCK:
        dc._REFRESH_FLIGHT.clear()


def _touch(path: str | os.PathLike, *, age: float = 0.0) -> None:
    """创建文件并可选地把 mtime 拨到 N 秒之前。"""
    path = os.fspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w", encoding="utf-8").write("[]")
    if age:
        now = time.time()
        os.utime(path, (now - age, now - age))


# ────────────────────────────────────────────────────────────────
# _assess: 表驱动纯判定
# ────────────────────────────────────────────────────────────────
class TestAssess:
    def test_static_exists(self, tmp_path):
        _touch(tmp_path / "board_index.json")
        coord = DataCoordinator(cache_dir=tmp_path)
        st = coord._assess(
            ARTIFACT_POLICY["board_index"],
            [tmp_path / "board_index.json"],
            TD,
            time.time(),
            {},
        )
        assert st.state == "static_ok"

    def test_static_missing(self, tmp_path):
        coord = DataCoordinator(cache_dir=tmp_path)
        st = coord._assess(
            ARTIFACT_POLICY["board_index"],
            [tmp_path / "board_index.json"],
            TD,
            time.time(),
            {},
        )
        assert st.state == "missing"

    def test_eod_dated_present(self, tmp_path):
        _touch(tmp_path / "sector_ranking_2026-08-05.json")
        coord = DataCoordinator(cache_dir=tmp_path)
        st = coord._assess(
            ARTIFACT_POLICY["sector_ranking"],
            [tmp_path / "sector_ranking_2026-08-05.json"],
            TD,
            time.time(),
            {},
        )
        assert st.state == "fresh"

    def test_eod_dated_missing(self, tmp_path):
        coord = DataCoordinator(cache_dir=tmp_path)
        st = coord._assess(
            ARTIFACT_POLICY["sector_ranking"],
            [tmp_path / "sector_ranking_2026-08-05.json"],
            TD,
            time.time(),
            {},
        )
        assert st.state == "missing"

    def test_intraday_dir_fresh(self, tmp_path):
        _touch(tmp_path / "sector_news" / TD / "半导体.json", age=60)
        coord = DataCoordinator(cache_dir=tmp_path)
        st = coord._assess(
            ARTIFACT_POLICY["sector_news"],
            [tmp_path / "sector_news" / TD],
            TD,
            time.time(),
            {},
        )
        assert st.state == "fresh"

    def test_intraday_dir_stale(self, tmp_path):
        _touch(tmp_path / "sector_news" / TD / "半导体.json", age=4000)  # > 1800s
        coord = DataCoordinator(cache_dir=tmp_path)
        st = coord._assess(
            ARTIFACT_POLICY["sector_news"],
            [tmp_path / "sector_news" / TD],
            TD,
            time.time(),
            {},
        )
        assert st.state == "stale"

    def test_intraday_dir_empty_is_missing(self, tmp_path):
        (tmp_path / "sector_news" / TD).mkdir(parents=True, exist_ok=True)
        coord = DataCoordinator(cache_dir=tmp_path)
        st = coord._assess(
            ARTIFACT_POLICY["sector_news"],
            [tmp_path / "sector_news" / TD],
            TD,
            time.time(),
            {},
        )
        assert st.state == "missing"

    def test_daily_needs_manifest_coverage(self, tmp_path, monkeypatch):
        _touch(tmp_path / "daily" / "600519_SH.parquet")
        coord = DataCoordinator(cache_dir=tmp_path)
        monkeypatch.setattr(coord, "_daily_covers", lambda td, need: True)
        st = coord._assess(
            ARTIFACT_POLICY["daily"],
            [tmp_path / "daily" / "600519_SH.parquet"],
            TD,
            time.time(),
            {"ticker": "600519.SH"},
        )
        assert st.state == "fresh"

    def test_daily_not_covered_is_missing(self, tmp_path, monkeypatch):
        _touch(tmp_path / "daily" / "600519_SH.parquet")
        coord = DataCoordinator(cache_dir=tmp_path)
        monkeypatch.setattr(coord, "_daily_covers", lambda td, need: False)
        st = coord._assess(
            ARTIFACT_POLICY["daily"],
            [tmp_path / "daily" / "600519_SH.parquet"],
            TD,
            time.time(),
            {"ticker": "600519.SH"},
        )
        assert st.state == "missing"


# ────────────────────────────────────────────────────────────────
# freshness: 只读, 不触发刷新
# ────────────────────────────────────────────────────────────────
def test_freshness_read_only(tmp_path):
    _touch(tmp_path / "board_index.json")
    coord = DataCoordinator(cache_dir=tmp_path)
    statuses = coord.freshness([{"artifact": "board_index"}], TD)
    assert len(statuses) == 1
    assert statuses[0].state == "static_ok"
    # 不产生后台刷新线程
    from advanced_trading_agent.data_agent import data_coordinator as dc

    with dc._FLIGHT_LOCK:
        assert dc._REFRESH_FLIGHT == {}


# ────────────────────────────────────────────────────────────────
# resolve: 非阻塞 + flight guard 只刷一次
# ────────────────────────────────────────────────────────────────
def test_resolve_starts_background_once(monkeypatch, tmp_path):
    # 制造陈旧新闻 + 缺失 eod 工件
    _touch(tmp_path / "sector_news" / TD / "半导体.json", age=4000)
    coord = DataCoordinator(cache_dir=tmp_path)
    started = threading.Event()
    release = threading.Event()
    calls: list[tuple] = []

    def fake_execute(actions, td, on_progress):
        calls.append((actions, td))
        started.set()
        release.wait(5)

    monkeypatch.setattr(coord, "_execute_refresh", fake_execute)
    res1 = coord.resolve(market_hotspot_needs(), TD)
    assert res1.background_refresh_started is True
    assert started.wait(2), "后台刷新线程未启动"

    # 同一天再次 resolve → flight guard 命中, 不重复起线程
    res2 = coord.resolve(market_hotspot_needs(), TD)
    assert res2.background_refresh_started is False

    release.set()
    _wait_flight_clear()
    assert len(calls) == 1


def _wait_flight_clear() -> None:
    from advanced_trading_agent.data_agent import data_coordinator as dc

    deadline = time.time() + 5
    while time.time() < deadline:
        with dc._FLIGHT_LOCK:
            if not dc._REFRESH_FLIGHT:
                return
        time.sleep(0.02)
    raise AssertionError("flight 未在 5s 内清空")


# ────────────────────────────────────────────────────────────────
# _plan_actions: 非交易日跳过 intraday 刷新
# ────────────────────────────────────────────────────────────────
def test_plan_actions_skips_intraday_on_non_session(monkeypatch):
    from advanced_trading_agent.data_agent.data_coordinator import (
        ArtifactStatus,
        DataCoordinator as DC,
    )

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.data_coordinator.is_market_session",
        lambda *a, **k: False,
    )
    coord = DC(cache_dir="unused")
    statuses = [
        ArtifactStatus("sector_news", "stale"),
        ArtifactStatus("sector_ranking", "missing"),
        ArtifactStatus("news", "stale"),
        ArtifactStatus("board_index", "missing"),
    ]
    actions = coord._plan_actions(statuses, TD)
    kinds = {a[0] for a in actions}
    assert "news_batch" not in kinds  # intraday stale 非交易日不刷
    assert "scan_cache" in kinds  # eod missing 仍补


def test_plan_actions_schedules_intraday_on_session():
    from advanced_trading_agent.data_agent.data_coordinator import (
        ArtifactStatus,
        DataCoordinator as DC,
    )

    coord = DC(cache_dir="unused")
    statuses = [ArtifactStatus("sector_news", "stale"), ArtifactStatus("news", "stale")]
    actions = coord._plan_actions(statuses, TD)
    kinds = {a[0] for a in actions}
    assert "news_batch" in kinds


# ────────────────────────────────────────────────────────────────
# refresh: 同步全量走 build()
# ────────────────────────────────────────────────────────────────
def test_refresh_calls_build(monkeypatch, tmp_path):
    calls = []

    def fake_build(**kwargs):
        calls.append(kwargs)

    # refresh 内部是 `from .build_cache import build`, patch 到 build_cache 模块
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.build_cache.build", fake_build
    )
    coord = DataCoordinator(cache_dir=tmp_path)
    report = coord.refresh(trade_date=TD, force_news=True, compute_signals=False)
    assert report.refreshed is True
    assert any(kw.get("force_news") is True for kw in calls)
    assert any(kw.get("compute_signals") is False for kw in calls)


# ────────────────────────────────────────────────────────────────
# 需求列表 helper
# ────────────────────────────────────────────────────────────────
def test_needs_helpers():
    assert {n["artifact"] for n in market_hotspot_needs()} >= {
        "sector_ranking",
        "news",
        "sector_news",
        "etf_spot",
    }
    tn = ticker_needs("600519.SH")
    assert any(n["artifact"] == "daily" and n["ticker"] == "600519.SH" for n in tn)
