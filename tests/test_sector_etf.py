from __future__ import annotations

from advanced_trading_agent.data_agent.scanner import ScanResult
from advanced_trading_agent.data_agent.sector_etf import SectorETFSelector


def _trend_rows(n: int = 30) -> list[dict]:
    """n 条单调上涨的 ETF 日线 (close 递增), 供 _etf_trend_quality 使用."""
    return [
        {
            "date": f"2026-06-{i % 28 + 1:02d}",
            "close": 1.0 + i * 0.1,
        }
        for i in range(n)
    ]


def test_sector_selector_defaults_to_saved_cache_without_auto_refresh():
    selector = SectorETFSelector(route_fn=lambda *_args, **_kwargs: [])

    assert selector.scanner._auto_refresh_cache is False


def test_sector_selector_can_opt_in_to_cache_refresh():
    selector = SectorETFSelector(
        route_fn=lambda *_args, **_kwargs: [],
        auto_refresh_cache=True,
    )

    assert selector.scanner._auto_refresh_cache is True


def test_sector_selector_maps_hot_sector_to_liquid_etf():
    calls: list[tuple[str, dict]] = []

    def fake_route(method, **kwargs):
        calls.append((method, kwargs))
        if method == "get_sector":
            return [
                {"sector_name": "半导体", "change_pct": 3.2, "strength_score": 4.0},
                {"sector_name": "银行", "change_pct": 0.5, "strength_score": 1.0},
            ]
        if method == "get_etf_spot":
            return [
                {"code": "512480.SH", "name": "半导体ETF", "amount": 800_000_000},
                {"code": "510300.SH", "name": "沪深300ETF", "amount": 900_000_000},
            ]
        if method == "get_news":
            return (
                [{"title": "半导体国产替代事件"}]
                if kwargs.get("sector") == "半导体"
                else []
            )
        raise AssertionError(method)

    scan_results = [
        ScanResult(
            "688001.SH",
            "芯片A",
            "hot_sector+limit_up",
            "半导体",
            9.0,
            "涨停池",
            extra={"all_sectors": ["半导体"]},
        ),
        ScanResult(
            "688002.SH",
            "芯片B",
            "hot_sector",
            "半导体",
            8.0,
            "热板",
            extra={"all_sectors": ["半导体"]},
        ),
        ScanResult(
            "688003.SH",
            "芯片C",
            "short_term_signal",
            "半导体",
            7.0,
            "趋势",
            extra={"all_sectors": ["半导体"]},
        ),
    ]

    selector = SectorETFSelector(route_fn=fake_route, top_sectors=3)
    candidates = selector.select(
        "2026-07-15", sector_query="半导体", scan_results=scan_results
    )

    assert candidates[0].sector_name == "半导体"
    assert candidates[0].primary_etf is not None
    assert candidates[0].primary_etf.code == "512480.SH"
    # 2026-08-13: 评分算法演进 (动量/轮动加权) 后半导体综合分 5.67 (旧 6.0)
    assert candidates[0].score >= 5
    assert any(call[0] == "get_etf_spot" for call in calls)


def test_select_reuses_scan_context_without_rescanning():
    """select() 收到 scan_results + scan_context 时不再触发内部 fallback 扫描."""
    scan_calls: list[str] = []

    class _FrozenScanner:
        _last_scan_context = {}

        def scan(self, trade_date):
            scan_calls.append(trade_date)
            raise AssertionError(
                "scanner.scan must be skipped when scan_results provided"
            )

    def fake_route(method, **kwargs):
        if method == "get_etf_spot":
            return [{"code": "512480.SH", "name": "半导体ETF", "amount": 800_000_000}]
        if method == "get_news":
            return []
        raise AssertionError(f"route_fn should not be reached for {method}")

    scan_results = [
        ScanResult(
            "688001.SH",
            "芯片A",
            "hot_sector",
            "半导体",
            9.0,
            "热板",
            extra={"all_sectors": ["半导体"]},
        ),
    ]
    scan_context = {
        "hot_sectors": [
            {"sector_name": "半导体", "change_pct": 3.2, "strength_score": 4.0}
        ]
    }

    selector = SectorETFSelector(
        scanner=_FrozenScanner(), route_fn=fake_route, top_sectors=3
    )
    candidates = selector.select(
        "2026-07-15", scan_results=scan_results, scan_context=scan_context
    )

    assert scan_calls == []
    assert candidates[0].sector_name == "半导体"
    assert candidates[0].primary_etf.code == "512480.SH"


def test_select_with_exclusions_forwards_scan_context(monkeypatch):
    """select_with_exclusions 透传 scan_context 给 select()."""
    calls: dict[str, dict] = {}

    def fake_select(self, trade_date, **kwargs):
        del self, trade_date
        calls["kwargs"] = kwargs
        return []

    monkeypatch.setattr(SectorETFSelector, "select", fake_select)
    selector = SectorETFSelector(route_fn=lambda *args, **kwargs: [])
    selector.select_with_exclusions(
        "2026-07-15",
        scan_results=[],
        scan_context={"hot_sectors": [{"sector_name": "半导体"}]},
    )
    assert calls["kwargs"]["scan_results"] == []
    assert calls["kwargs"]["scan_context"] == {
        "hot_sectors": [{"sector_name": "半导体"}]
    }


def test_etf_trend_quality_cache_hit_skips_vendor(monkeypatch):
    """缓存命中时不联网 (get_vendor_impl 不被调用)."""
    rows = _trend_rows(30)
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_etf_daily",
        lambda *args, **kwargs: rows,
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("vendor impl must not be called on cache hit")

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.vendor_router.get_vendor_impl",
        forbidden,
    )
    score = SectorETFSelector._etf_trend_quality("512480.SH")
    assert 0.1 <= score <= 1.0
    assert score > 0.5  # 单调上涨 → 趋势确认


def test_etf_trend_quality_cache_miss_falls_back_to_vendor(monkeypatch):
    """缓存 miss → route_to_vendor 兜底 (local_cache 优先 + 自愈写缓存)."""
    rows = _trend_rows(30)
    route_calls: list[tuple] = []
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_etf_daily",
        lambda *args, **kwargs: [],
    )

    def fake_route(method, **kwargs):
        route_calls.append((method, kwargs.get("code")))
        return rows

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.vendor_router.route_to_vendor",
        fake_route,
    )
    score = SectorETFSelector._etf_trend_quality("512480.SH")
    assert route_calls == [("get_etf_daily", "512480.SH")]
    assert score > 0.5


def test_etf_trend_quality_uses_provided_rows_without_network(monkeypatch):
    """单 ETF 路径把已拉取的日线传入时, 缓存与 vendor 都不再触碰."""
    rows = _trend_rows(30)

    def forbidden(*args, **kwargs):
        raise AssertionError(
            "cache/vendor must not be touched when daily_rows provided"
        )

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_etf_daily",
        forbidden,
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.vendor_router.get_vendor_impl",
        forbidden,
    )
    score = SectorETFSelector._etf_trend_quality("512480.SH", daily_rows=rows)
    assert score > 0.5


def test_etf_trend_quality_neutral_when_no_source_data(monkeypatch):
    """缓存与 vendor 均无数据 → 中性 0.5 (不虚构)."""
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_etf_daily",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.vendor_router.get_vendor_impl",
        lambda *args, **kwargs: None,
    )
    assert SectorETFSelector._etf_trend_quality("512480.SH") == 0.5


def test_sector_selector_explains_why_sector_is_not_good_without_etf_or_events():
    def fake_route(method, **kwargs):
        if method == "get_sector":
            return [
                {"sector_name": "冷门主题", "change_pct": 0.1, "strength_score": 0.2}
            ]
        if method == "get_etf_spot":
            return [{"code": "510300.SH", "name": "沪深300ETF", "amount": 900_000_000}]
        if method == "get_news":
            return []
        raise AssertionError(method)

    selector = SectorETFSelector(route_fn=fake_route, top_sectors=3)
    explanation = selector.explain_sector("冷门主题", "2026-07-15")

    assert explanation["verdict"] == "暂不适合"
    assert any("未匹配到可交易ETF" in risk for risk in explanation["risks"])
    assert any("缺少新闻" in risk for risk in explanation["risks"])
