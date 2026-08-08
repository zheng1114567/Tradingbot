"""background_refresh (ADR-0028): startup preheat + after-hours refresh.

调度逻辑测试全部 mock 掉 ``build_cache.build`` —— 单测绝不打网络/跑真实采集。
模块级单例状态 (``_STARTED`` / ``_REFRESHED_DATES``) 每个测试前后复位,
避免一个测试的启动状态泄漏到下一个。
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import Mock

import pytest

import advanced_trading_agent.web.background_refresh as background_refresh


@pytest.fixture(autouse=True)
def _reset_background_refresh_state():
    """复位模块级单例状态 (线程 flag / 线程引用 / 已刷新日期)."""
    background_refresh._STARTED = False
    background_refresh._THREAD = None
    background_refresh._REFRESHED_DATES.clear()
    yield
    background_refresh._STARTED = False
    background_refresh._THREAD = None
    background_refresh._REFRESHED_DATES.clear()


def _mock_build(monkeypatch, tmp_path) -> Mock:
    """把真实 ``build_cache.build`` 换成瞬间返回的 mock."""
    build_mock = Mock(return_value=tmp_path / "local_cache")
    monkeypatch.setattr(background_refresh.build_cache, "build", build_mock)
    return build_mock


def test_disabled_env_does_not_start(monkeypatch):
    """ATA_BACKGROUND_REFRESH=0/false/no/off → 不启动线程 (大小写/空白兼容)."""
    for value in ("0", "false", "no", "off", "FALSE", " OFF "):
        monkeypatch.setenv("ATA_BACKGROUND_REFRESH", value)
        assert background_refresh.background_refresh_enabled() is False
        assert background_refresh.start_background_refresh() is None
    assert background_refresh._STARTED is False


def test_default_enabled(monkeypatch):
    """未设置 ATA_BACKGROUND_REFRESH → 默认开启."""
    monkeypatch.delenv("ATA_BACKGROUND_REFRESH", raising=False)
    assert background_refresh.background_refresh_enabled() is True


def test_start_is_idempotent(monkeypatch, tmp_path):
    """start_background_refresh 调两次 → 同一个线程, 预热只跑一次 build."""
    monkeypatch.setenv("ATA_BACKGROUND_REFRESH", "1")
    build_mock = _mock_build(monkeypatch, tmp_path)
    # 循环内 sleep 直接抛 SystemExit 让后台线程快速退出,
    # 避免 60s 轮询 busy-loop 拖慢整个 pytest 进程。线程顶层包一层 catch,
    # 否则 pytest 会在进程退出时报 PytestUnhandledThreadExceptionWarning。
    _real_loop = background_refresh._refresh_loop

    def _safe_loop():
        try:
            _real_loop()
        except SystemExit:
            pass

    monkeypatch.setattr(background_refresh, "_refresh_loop", _safe_loop)
    monkeypatch.setattr(background_refresh.time, "sleep", Mock(side_effect=SystemExit))

    t1 = background_refresh.start_background_refresh()
    t2 = background_refresh.start_background_refresh()

    assert t1 is not None
    assert t1 is t2
    t1.join(timeout=5)
    assert not t1.is_alive()
    # 幂等: 第二次调用没有触发第二次预热
    assert build_mock.call_count == 1


def test_after_hours_same_day_refreshed_once(monkeypatch, tmp_path):
    """15:30 前不刷新; 15:30 后首次刷新; 同一天再轮询命中 _REFRESHED_DATES 跳过."""
    monkeypatch.setenv("ATA_BACKGROUND_REFRESH", "1")
    build_mock = _mock_build(monkeypatch, tmp_path)

    # 盘后窗口未到 (15:29) → 不触发
    assert (
        background_refresh._maybe_after_hours_refresh(datetime(2026, 7, 10, 15, 29))
        is False
    )
    assert build_mock.call_count == 0

    # 15:30 起第一次轮询 → 触发一次 build
    assert (
        background_refresh._maybe_after_hours_refresh(datetime(2026, 7, 10, 15, 30))
        is True
    )
    assert build_mock.call_count == 1

    # 同一天第二次轮询 → 已刷新, 不重复
    assert (
        background_refresh._maybe_after_hours_refresh(datetime(2026, 7, 10, 16, 0))
        is False
    )
    assert build_mock.call_count == 1


def test_build_failure_swallowed_and_retried(monkeypatch, tmp_path):
    """build 失败 → 不抛异常、不写 _REFRESHED_DATES, 下一轮重试."""
    monkeypatch.setenv("ATA_BACKGROUND_REFRESH", "1")
    build_mock = Mock(side_effect=RuntimeError("vendor down"))
    monkeypatch.setattr(background_refresh.build_cache, "build", build_mock)

    assert (
        background_refresh._maybe_after_hours_refresh(datetime(2026, 7, 10, 16, 0))
        is True
    )
    assert build_mock.call_count == 1
    assert background_refresh._REFRESHED_DATES == set()

    # 下一轮轮询重试
    assert (
        background_refresh._maybe_after_hours_refresh(datetime(2026, 7, 10, 16, 1))
        is True
    )
    assert build_mock.call_count == 2
