"""Tests for MarketScanner and ScanBundle."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from advanced_trading_agent.data_agent.scanner import (
    MarketScanner,
    ScanBundle,
    ScanDataPackage,
    ScanResult,
    route_to_local_cache_only,
    route_to_vendor,
)


class TestScanResult:
    def test_creation(self):
        r = ScanResult(
            ticker="000001.SZ",
            name="平安银行",
            source="hot_sector",
            sector="银行",
            score=7.5,
            reason="跨 2 个热点板块",
        )
        assert r.ticker == "000001.SZ"
        assert r.score == 7.5
        assert "热点板块" in r.reason


class TestScanBundle:
    def test_creation_empty(self):
        bundle = ScanBundle(trade_date="2026-07-10", results=[])
        assert bundle.trade_date == "2026-07-10"
        assert bundle.results == []
        assert bundle.shared_raw == {}
        assert bundle.ticker_data == {}
        assert bundle.route_trace == []

    def test_creation_with_data(self):
        results = [
            ScanResult(
                ticker="000001.SZ",
                name="平安银行",
                source="hot_sector",
                sector="银行",
                score=8.0,
                reason="test",
            ),
        ]
        shared = {"market": [], "sector_context": [], "risk": {}}
        ticker_data = {
            "000001.SZ": {"daily": [{"close": 10.5}], "capital_flow": [], "news": []}
        }
        trace = [{"method": "get_daily", "vendor": "akshare", "status": "success"}]

        bundle = ScanBundle(
            trade_date="2026-07-10",
            results=results,
            shared_raw=shared,
            ticker_data=ticker_data,
            route_trace=trace,
        )
        assert len(bundle.results) == 1
        assert "000001.SZ" in bundle.ticker_data
        assert bundle.ticker_data["000001.SZ"]["daily"][0]["close"] == 10.5
        assert len(bundle.route_trace) == 1


class TestMarketScanner:
    def test_normalize_ticker_sh(self):
        assert MarketScanner._normalize_ticker("600000") == "600000.SH"

    def test_normalize_ticker_sz(self):
        assert MarketScanner._normalize_ticker("000001") == "000001.SZ"

    def test_normalize_ticker_sz_3xx(self):
        assert MarketScanner._normalize_ticker("300750") == "300750.SZ"

    def test_normalize_ticker_bj(self):
        assert MarketScanner._normalize_ticker("830799") == "830799.BJ"

    def test_normalize_already_formatted(self):
        assert MarketScanner._normalize_ticker("000001.SZ") == "000001.SZ"

    def test_format_results_empty(self):
        scanner = MarketScanner()
        assert "未发现" in scanner.format_results([])

    def test_format_results_with_data(self):
        scanner = MarketScanner()
        results = [
            ScanResult(
                ticker="000001.SZ",
                name="平安银行",
                source="hot_sector+limit_up",
                sector="银行",
                score=8.5,
                reason="涨停池; 跨 2 个热点板块",
            ),
            ScanResult(
                ticker="600000.SH",
                name="浦发银行",
                source="northbound",
                sector="银行",
                score=4.0,
                reason="北向资金关注",
            ),
        ]
        output = scanner.format_results(results)
        assert "000001.SZ" in output
        assert "600000.SH" in output
        assert "8.5" in output
        assert "平安银行" in output

    def test_scan_with_no_data_does_not_crash(self):
        """Scanner should handle the case where vendor data is unavailable gracefully."""
        scanner = MarketScanner(top_sectors=3, top_n=10)
        results = scanner.scan()
        assert isinstance(results, list)

    def test_scan_auto_refreshes_cache_before_scanning(self, monkeypatch):
        calls = []

        def fake_ensure(trade_date, compute_signals=True):
            calls.append((trade_date, compute_signals))

        monkeypatch.setattr(
            "advanced_trading_agent.data_agent.scanner.ensure_scan_cache", fake_ensure
        )

        scanner = MarketScanner(auto_refresh_cache=True)
        monkeypatch.setattr(scanner, "_scan_hot_sectors", lambda *args, **kwargs: None)
        monkeypatch.setattr(scanner, "_scan_limit_up", lambda *args, **kwargs: None)
        monkeypatch.setattr(scanner, "_scan_northbound", lambda *args, **kwargs: None)
        monkeypatch.setattr(scanner, "_scan_dragon_tiger", lambda *args, **kwargs: None)
        monkeypatch.setattr(
            scanner, "_scan_short_term_signals", lambda *args, **kwargs: None
        )

        results = scanner.scan("2026-07-10")

        assert results == []
        assert calls == [("2026-07-10", True)]

    def test_scan_without_auto_refresh_does_not_touch_network(self, monkeypatch):
        scanner = MarketScanner(auto_refresh_cache=False)
        refresh = MagicMock(
            side_effect=AssertionError("fast scan must not refresh cache")
        )
        monkeypatch.setattr(
            "advanced_trading_agent.data_agent.scanner.ensure_scan_cache", refresh
        )
        monkeypatch.setattr(scanner, "_scan_hot_sectors", lambda *args, **kwargs: None)
        monkeypatch.setattr(scanner, "_scan_limit_up", lambda *args, **kwargs: None)
        monkeypatch.setattr(scanner, "_scan_northbound", lambda *args, **kwargs: None)
        monkeypatch.setattr(scanner, "_scan_dragon_tiger", lambda *args, **kwargs: None)
        monkeypatch.setattr(
            scanner, "_scan_short_term_signals", lambda *args, **kwargs: None
        )

        assert scanner.scan("2026-07-10") == []
        refresh.assert_not_called()

    def test_default_route_reads_local_cache_only(self, monkeypatch):
        calls = []

        monkeypatch.setattr(
            "advanced_trading_agent.data_agent.scanner.ensure_default_vendor_registration",
            lambda: None,
        )

        def fake_get_vendor_impl(method, vendor):
            calls.append((method, vendor))

            def impl(**kwargs):
                return [{"source": vendor, "method": method, **kwargs}]

            return impl

        monkeypatch.setattr(
            "advanced_trading_agent.data_agent.scanner.get_vendor_impl",
            fake_get_vendor_impl,
        )

        scanner = MarketScanner(auto_refresh_cache=False)
        result = scanner._route_fn("get_sector", top_n=3, trade_date="2026-07-10")

        assert calls == [("get_sector", "local_cache")]
        assert result[0]["source"] == "local_cache"

    def test_data_mode_offline_strict_uses_local_cache_only(self):
        scanner = MarketScanner(data_mode="offline_strict")

        assert scanner.data_mode == "offline_strict"
        assert scanner._cache_only is True
        assert scanner._auto_refresh_cache is False
        assert scanner._route_fn is route_to_local_cache_only

    def test_data_mode_live_fallback_uses_vendor_router(self):
        scanner = MarketScanner(data_mode="live_fallback")

        assert scanner.data_mode == "live_fallback"
        assert scanner._cache_only is False
        assert scanner._auto_refresh_cache is False
        assert scanner._route_fn is route_to_vendor

    def test_data_mode_background_build_uses_local_cache_with_refresh(self):
        scanner = MarketScanner(data_mode="background_build")

        assert scanner.data_mode == "background_build"
        assert scanner._cache_only is True
        assert scanner._auto_refresh_cache is True
        assert scanner._route_fn is route_to_local_cache_only

    def test_legacy_cache_flags_infer_data_mode(self):
        assert MarketScanner(cache_only=False).data_mode == "live_fallback"
        assert MarketScanner(auto_refresh_cache=True).data_mode == "background_build"

    def test_data_mode_rejects_conflicting_legacy_flags(self):
        try:
            MarketScanner(data_mode="live_fallback", cache_only=True)
        except ValueError as exc:
            assert "cache_only" in str(exc)
        else:  # pragma: no cover - assertion clarity
            raise AssertionError("conflicting cache_only flag must be rejected")

    def test_select_candidates_enforces_sector_cap(self):
        scanner = MarketScanner(top_n=10, base_candidates=10, per_sector_cap=2)
        ranked = [
            ScanResult(
                ticker="000001.SZ",
                name="A",
                source="hot_sector",
                sector="银行",
                score=10.0,
                reason="",
            ),
            ScanResult(
                ticker="000002.SZ",
                name="B",
                source="hot_sector",
                sector="银行",
                score=9.8,
                reason="",
            ),
            ScanResult(
                ticker="000003.SZ",
                name="C",
                source="hot_sector",
                sector="银行",
                score=9.6,
                reason="",
            ),
            ScanResult(
                ticker="000004.SZ",
                name="D",
                source="hot_sector",
                sector="券商",
                score=9.4,
                reason="",
            ),
            ScanResult(
                ticker="000005.SZ",
                name="E",
                source="hot_sector",
                sector="券商",
                score=9.2,
                reason="",
            ),
            ScanResult(
                ticker="000006.SZ",
                name="F",
                source="hot_sector",
                sector="科技",
                score=9.0,
                reason="",
            ),
        ]
        ctx = {
            "hot_sectors": [
                {"sector_name": "银行", "strength_score": 3.0, "change_pct": 2.0}
            ]
        }

        selected = scanner._select_candidates(ranked, ctx)

        assert len([r for r in selected if r.sector == "银行"]) == 2
        assert selected[0].ticker == "000001.SZ"
        assert selected[1].ticker == "000002.SZ"
        assert "000003.SZ" not in {r.ticker for r in selected}

    def test_dynamic_candidate_limit_shrinks_when_sectors_concentrated(self):
        scanner = MarketScanner(top_n=15, base_candidates=12, per_sector_cap=5)
        ranked = [
            ScanResult(
                ticker=f"00000{i}.SZ",
                name=str(i),
                source="hot_sector",
                sector="银行",
                score=10 - i * 0.1,
                reason="",
            )
            for i in range(1, 10)
        ]
        ranked += [
            ScanResult(
                ticker="600001.SH",
                name="X",
                source="hot_sector",
                sector="券商",
                score=8.0,
                reason="",
            ),
            ScanResult(
                ticker="600002.SH",
                name="Y",
                source="hot_sector",
                sector="券商",
                score=7.9,
                reason="",
            ),
        ]
        ctx = {
            "hot_sectors": [
                {"sector_name": "银行", "strength_score": 3.5, "change_pct": 3.2},
                {"sector_name": "券商", "strength_score": 2.0, "change_pct": 1.0},
            ]
        }

        limit = scanner._dynamic_candidate_limit(ranked, ctx)
        assert limit == 10

    def test_dynamic_candidate_limit_widens_when_breadth_is_high(self):
        scanner = MarketScanner(top_n=15, base_candidates=12, per_sector_cap=5)
        sectors = ["银行", "券商", "科技", "军工", "电力", "医药"]
        ranked = [
            ScanResult(
                ticker=f"{i:06d}.SZ",
                name=str(i),
                source="hot_sector",
                sector=sector,
                score=10 - i * 0.1,
                reason="",
            )
            for i, sector in enumerate(sectors, start=1)
        ]
        ctx = {
            "hot_sectors": [
                {"sector_name": "银行", "strength_score": 3.5, "change_pct": 3.2},
                {"sector_name": "券商", "strength_score": 3.2, "change_pct": 2.9},
                {"sector_name": "科技", "strength_score": 3.0, "change_pct": 2.8},
                {"sector_name": "军工", "strength_score": 2.7, "change_pct": 2.6},
            ]
        }

        limit = scanner._dynamic_candidate_limit(ranked, ctx)
        assert limit == 15

    # -- collect_shared_data --

    def test_collect_shared_data_returns_expected_keys(self):
        scanner = MarketScanner()
        shared = scanner.collect_shared_data("2026-07-10")
        assert "market" in shared
        assert "sector_context" in shared
        assert "risk" in shared
        assert "st_status" in shared["risk"]
        assert "suspended" in shared["risk"]
        assert "delisting" in shared["risk"]

    def test_collect_shared_data_all_values_are_lists_or_dicts(self):
        scanner = MarketScanner()
        shared = scanner.collect_shared_data("2026-07-10")
        assert isinstance(shared["market"], list)
        assert isinstance(shared["sector_context"], list)
        assert isinstance(shared["risk"], dict)

    # -- collect_ticker_data --

    def test_collect_ticker_data_returns_expected_keys(self):
        scanner = MarketScanner()
        data = scanner.collect_ticker_data("000001.SZ", "2026-07-10")
        assert "daily" in data
        assert "capital_flow" in data
        assert "news" in data

    def test_collect_ticker_data_all_values_are_lists(self):
        scanner = MarketScanner()
        data = scanner.collect_ticker_data("000001.SZ", "2026-07-10")
        assert isinstance(data["daily"], list)
        assert isinstance(data["capital_flow"], list)
        assert isinstance(data["news"], list)

    def test_collect_ticker_data_records_get_news_cache_hit_in_trace(self, monkeypatch):
        """回归: 新闻命中缓存时 get_news 不路由, 但 trace 要记录 cache 覆盖,
        否则健康缓存场景下审计误报"热点链路方法未完全覆盖 / 缺失 get_news"."""
        from advanced_trading_agent.data_agent.scanner import MarketScanner

        monkeypatch.setattr(
            "advanced_trading_agent.data_agent.local_cache.get_cached_news",
            lambda ticker, trade_date=None: [{"title": "缓存新闻", "url": "u1"}],
        )
        scanner = MarketScanner(cache_only=True, auto_refresh_cache=False)
        trace: list[dict] = []
        data = scanner.collect_ticker_data(
            "000001.SZ",
            "2026-07-10",
            route_trace=trace,
            prefer_cached_news=True,
            allow_live_news=False,
        )

        assert data["news"]
        news_rows = [r for r in trace if r.get("method") == "get_news"]
        assert news_rows, "cache-hit get_news 必须出现在 route_trace"
        assert news_rows[0]["status"] == "success"
        assert news_rows[0]["stage"] == "ticker"
        assert news_rows[0]["vendor"] == "local_cache"

    def test_collect_ticker_data_enriches_cached_news_full_text(self, monkeypatch):
        class FakeResponse:
            status_code = 200
            apparent_encoding = "utf-8"
            encoding = "utf-8"
            text = (
                "<html><body>"
                "<p>Ping An Bank released a detailed operating update with retail banking evidence.</p>"
                "<p>The full article contains enough context for downstream trading agents.</p>"
                "</body></html>"
            )

            def raise_for_status(self):
                return None

        def fake_route(method, **kwargs):
            return []

        def fake_news(ticker, *, trade_date=None):
            return [
                {
                    "title": "Ping An Bank operating update",
                    "summary": "Short summary",
                    "url": "https://example.test/news",
                }
            ]

        def fake_get(url, **kwargs):
            assert url == "https://example.test/news"
            return FakeResponse()

        monkeypatch.setattr(
            "advanced_trading_agent.data_agent.local_cache.get_cached_news", fake_news
        )
        monkeypatch.setattr(
            "advanced_trading_agent.data_agent.news_text.requests.get", fake_get
        )

        scanner = MarketScanner(route_fn=fake_route)
        data = scanner.collect_ticker_data("000001.SZ", "2026-07-10")

        news = data["news"][0]
        assert news["full_text_source"] == "scanner"
        assert news["full_text_attempted"] is True
        assert news["content_status"] == "full_text"
        assert "downstream trading agents" in news["evidence_text"]

    # -- scan_and_collect --

    def test_scan_and_collect_returns_scan_bundle(self):
        scanner = MarketScanner(top_sectors=3, top_n=5)
        bundle = scanner.scan_and_collect("2026-07-10", top_n=3)
        assert isinstance(bundle, ScanBundle)
        assert bundle.trade_date == "2026-07-10"
        assert isinstance(bundle.results, list)
        assert isinstance(bundle.shared_raw, dict)
        assert isinstance(bundle.ticker_data, dict)
        assert isinstance(bundle.route_trace, list)

    def test_scan_and_collect_only_collects_top_n(self):
        scanner = MarketScanner(top_sectors=3, top_n=10)
        bundle = scanner.scan_and_collect("2026-07-10", top_n=3)
        # ticker_data should have at most top_n entries
        assert len(bundle.ticker_data) <= 3
        # each entry in ticker_data should correspond to a scan result
        result_tickers = {r.ticker for r in bundle.results[:3]}
        for ticker in bundle.ticker_data:
            assert ticker in result_tickers

    def test_scan_bundle_raw_for_ticker_returns_canonical_payload(self):
        bundle = ScanBundle(
            trade_date="2026-07-10",
            results=[],
            shared_raw={
                "market": [{"close": 3000}],
                "sector_context": [{"sector_name": "银行"}],
                "limit_up_summary": {"first_board": 1},
                "dragon_tiger": [{"code": "000001"}],
                "market_breadth": {"advance_count": 10},
                "risk": {"st_status": [], "suspended": [], "delisting": []},
            },
            ticker_data={
                "000001.SZ": {
                    "daily": [{"close": 10}],
                    "capital_flow": [{"net_mf_amount": 1}],
                    "news": [{"title": "news"}],
                }
            },
            route_trace=[{"method": "get_daily", "status": "success"}],
        )

        payload = bundle.raw_for_ticker("000001.SZ")

        assert payload["daily"] == [{"close": 10}]
        assert payload["market"] == [{"close": 3000}]
        assert payload["market_breadth"] == {"advance_count": 10}
        assert payload["news"] == [{"title": "news"}]
        assert payload["route_trace"] == bundle.route_trace

    def test_scan_bundle_package_for_ticker_returns_raw_and_cleaned_payloads(self):
        bundle = ScanBundle(
            trade_date="2026-07-10",
            results=[],
            shared_raw={"market": [], "sector_context": [], "risk": {}},
            ticker_data={
                "000001.SZ": {
                    "daily": [
                        {
                            "ts_code": "000001.SZ",
                            "trade_date": "20260710",
                            "open": 10.0,
                            "high": 10.5,
                            "low": 9.9,
                            "close": 10.2,
                            "pre_close": 10.0,
                            "pct_chg": 2.0,
                            "vol": 1000,
                            "amount": 10200,
                        }
                    ],
                    "capital_flow": [],
                    "news": [{"title": "news", "summary": "summary"}],
                }
            },
            route_trace=[{"method": "get_daily", "status": "success"}],
        )

        package = bundle.package_for_ticker("000001.SZ")

        assert isinstance(package, ScanDataPackage)
        assert package.raw_payload["daily"][0]["close"] == 10.2
        assert package.cleaned_payload["daily"]["record_count"] == 1
        assert package.cleaned_payload["news"]["record_count"] == 1
        assert package.route_trace == bundle.route_trace

    def test_scan_and_collect_empty_results(self):
        """When scan finds nothing, scan_and_collect returns empty bundle."""
        scanner = MarketScanner(top_sectors=0, top_n=5)
        with patch.object(scanner, "scan", return_value=[]):
            bundle = scanner.scan_and_collect("2026-07-10", top_n=3)
        assert isinstance(bundle, ScanBundle)
        assert bundle.results == []
        assert bundle.ticker_data == {}

    # -- _safe_fetch --

    def test_safe_fetch_returns_list_on_error(self):
        """_safe_fetch should return empty list when vendor fails."""
        scanner = MarketScanner()
        trace: list = []
        result = scanner._safe_fetch("nonexistent_method", trace)
        assert isinstance(result, list)
        assert result == []

    def test_safe_fetch_records_error_in_trace(self):
        scanner = MarketScanner()
        trace: list = []
        scanner._safe_fetch("nonexistent_method", trace)
        errors = [t for t in trace if t.get("status") == "error"]
        assert len(errors) >= 1

    def test_safe_fetch_success(self):
        scanner = MarketScanner()
        mock_route = MagicMock(return_value=[{"close": 10.0}])
        scanner._route_fn = mock_route
        trace: list = []
        result = scanner._safe_fetch("get_daily", trace, code="000001.SZ")
        assert result == [{"close": 10.0}]


# ── 2026-08-05 H7: 2 channel 静默失败对齐 northbound 黄金标准 ──────────
# 之前 _scan_limit_up / _scan_dragon_tiger 失败时只 logger.warning + return,
# ctx 不写入 status. 新行为: except 分支 + 非预期类型分支都写 ctx[xxx_status].
class TestChannelStatusAlignment:
    def test_limit_up_writes_ctx_status_on_exception(self):
        """`_route_fn` 抛异常时, ctx 必须写入 limit_up_status=unavailable."""
        scanner = MarketScanner()

        def boom(method, **kwargs):
            raise RuntimeError("vendor timeout")

        scanner._route_fn = boom
        scorer: dict = {}
        ctx: dict = {}
        scanner._scan_limit_up("2026-08-05", scorer, ctx, [])

        assert ctx["limit_up_status"]["status"] == "unavailable"
        assert "vendor timeout" in ctx["limit_up_status"]["reason"]

    def test_limit_up_writes_ctx_status_on_non_dict(self):
        """vendor 返回非 dict 时, ctx 也必须写入 unavailable."""
        scanner = MarketScanner()
        scanner._route_fn = MagicMock(return_value="not a dict")
        scorer: dict = {}
        ctx: dict = {}
        scanner._scan_limit_up("2026-08-05", scorer, ctx, [])

        assert ctx["limit_up_status"]["status"] == "unavailable"
        assert "non-dict" in ctx["limit_up_status"]["reason"]

    def test_dragon_tiger_writes_ctx_status_on_exception(self):
        """_scan_dragon_tiger 抛异常时, ctx 必须写入 dragon_tiger_status."""
        scanner = MarketScanner()

        def boom(method, **kwargs):
            raise RuntimeError("akshare 502")

        scanner._route_fn = boom
        scorer: dict = {}
        ctx: dict = {}
        scanner._scan_dragon_tiger("2026-08-05", scorer, ctx, [])

        assert ctx["dragon_tiger_status"]["status"] == "unavailable"
        assert "akshare 502" in ctx["dragon_tiger_status"]["reason"]

    def test_dragon_tiger_writes_ctx_status_on_non_list(self):
        """vendor 返回非 list 时, ctx 也必须写入 unavailable."""
        scanner = MarketScanner()
        scanner._route_fn = MagicMock(return_value={"wrong": "shape"})
        scorer: dict = {}
        ctx: dict = {}
        scanner._scan_dragon_tiger("2026-08-05", scorer, ctx, [])

        assert ctx["dragon_tiger_status"]["status"] == "unavailable"
        assert "non-list" in ctx["dragon_tiger_status"]["reason"]


class TestFallbackToSectorNews:
    def _results_dir(self, tmp_path):
        from advanced_trading_agent.config import config

        old = config._config.get("results_dir")
        config._config["results_dir"] = str(tmp_path)
        return old

    def _restore(self, old):
        from advanced_trading_agent.config import config

        config._config["results_dir"] = old

    def _write_sector_news(self, results_dir, trade_date, sector, items):
        import json

        d = results_dir / "local_cache" / "sector_news" / trade_date
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{sector}.json").write_text(json.dumps(items), "utf-8")

    def test_fallback_reads_real_cache_path(self, tmp_path, monkeypatch):
        old = self._results_dir(tmp_path)
        # 隔离步骤 1: local_cache 模块导入时冻结的 _CACHE_DIR 可能指向真实缓存
        monkeypatch.setattr(
            "advanced_trading_agent.data_agent.local_cache.get_ticker_recent_news",
            lambda *a, **k: [],
        )
        try:
            self._write_sector_news(
                tmp_path,
                "2026-07-31",
                "半导体",
                [{"title": "当日板块新闻", "code": "688001.SH"}],
            )
            result = MarketScanner._fallback_to_sector_news("000001.SZ", "2026-07-31")
            assert result, "当日 sector_news 兜底应命中"
            assert result[0]["title"] == "当日板块新闻"
        finally:
            self._restore(old)

    def test_fallback_nearest_prior_day(self, tmp_path, monkeypatch):
        old = self._results_dir(tmp_path)
        monkeypatch.setattr(
            "advanced_trading_agent.data_agent.local_cache.get_ticker_recent_news",
            lambda *a, **k: [],
        )
        try:
            self._write_sector_news(
                tmp_path,
                "2026-07-30",
                "创新药",
                [{"title": "上日板块新闻", "code": "600276.SH"}],
            )
            # 请求 07-31 无当日目录 → 应退化到最近的 07-30
            result = MarketScanner._fallback_to_sector_news("000001.SZ", "2026-07-31")
            assert result, "最近日期 sector_news 兜底应命中"
            assert result[0]["title"] == "上日板块新闻"
            assert result[0]["_fallback"] == "sector_news"
        finally:
            self._restore(old)


class TestScanRouteTraceStage:
    """Route trace rows must carry a pipeline-stage tag (discovery/shared/ticker).

    The console audit (_market_data_quality_snapshot) buckets methods by the
    ``stage`` field; production trace rows previously had no stage, so every
    hotspot-chain method was reported missing regardless of actual coverage.
    """

    @staticmethod
    def _fake_route(method, **kwargs):
        if method == "get_sector":
            return [{"sector_name": "新能源", "strength_score": 3.0, "change_pct": 2.0}]
        if method == "get_sector_constituents":
            return [{"code": "300750.SZ", "name": "宁德时代"}]
        if method == "get_limit_up_tiers":
            return {
                "first_board": 1,
                "stocks": [{"code": "300750.SZ", "board_count": 1}],
            }
        if method == "get_northbound_top10":
            return [{"code": "300750.SZ", "net_buy": 1e8}]
        if method == "get_dragon_tiger":
            return [{"代码": "300750.SZ"}]
        if method == "get_daily":
            return [{"trade_date": "2026-07-10", "close": 10.0}]
        if method == "get_market_breadth":
            return {"advance_count": 10}
        return []

    def test_scan_tags_discovery_methods_into_route_trace(self):
        scanner = MarketScanner(top_sectors=3, top_n=5, route_fn=self._fake_route)
        trace: list[dict] = []
        results = scanner.scan("2026-07-10", route_trace=trace)

        assert results  # fake universe must yield at least one candidate
        assert trace, "discovery phase should record route attempts"
        methods = {row["method"] for row in trace}
        for expected in (
            "get_sector",
            "get_sector_constituents",
            "get_limit_up_tiers",
            "get_northbound_top10",
            "get_dragon_tiger",
        ):
            assert expected in methods
        for row in trace:
            assert row.get("stage") == "discovery"

    def test_scan_and_collect_tags_each_stage(self):
        scanner = MarketScanner(top_sectors=3, top_n=5, route_fn=self._fake_route)
        bundle = scanner.scan_and_collect("2026-07-10", top_n=3)

        assert bundle.route_trace
        assert all(row.get("stage") for row in bundle.route_trace)
        staged = {(row["stage"], row["method"]) for row in bundle.route_trace}
        for method in (
            "get_sector",
            "get_sector_constituents",
            "get_limit_up_tiers",
            "get_northbound_top10",
            "get_dragon_tiger",
        ):
            assert ("discovery", method) in staged
        for method in (
            "get_daily",
            "get_sector",
            "get_limit_up_tiers",
            "get_dragon_tiger",
            "get_market_breadth",
            "get_st_status",
            "get_suspended",
            "get_delisting",
        ):
            assert ("shared", method) in staged
        assert any(
            (stage, method) == ("ticker", "get_daily") for stage, method in staged
        )


# ── 2026-08-08: cache_only 扫描禁止在线修复 ──────────────────────────────
# cache_only=True 时 get_daily / get_capital_flow 必须透传
# allow_online_repair=False, 否则缓存 miss 时 get_cached_daily 默认在线抓取
# (allow_online_repair=True), cache_only 名存实亡 → 一次扫描 11.8s (baostock
# 2-6s/只实时补数)。
class TestCacheOnlyDisablesOnlineRepair:
    """cache_only 模式下 get_daily / get_capital_flow 不得触发在线修复."""

    @staticmethod
    def _capturing_scanner(monkeypatch, **kwargs):
        """Build a scanner whose _safe_fetch records (method, stage, kwargs)."""
        calls = []

        def fake_safe_fetch(method, route_trace, *, stage=None, **kw):
            calls.append((method, stage, kw))
            return []

        scanner = MarketScanner(**kwargs)
        monkeypatch.setattr(scanner, "_safe_fetch", fake_safe_fetch)
        return scanner, calls

    @staticmethod
    def _daily_kwargs(calls, method="get_daily"):
        return [kw for m, _stage, kw in calls if m == method]

    def test_ticker_daily_cache_only_disables_online_repair(self, monkeypatch):
        scanner, calls = self._capturing_scanner(monkeypatch, cache_only=True)
        scanner.collect_ticker_data("000001.SZ", "2026-07-10", include_news=False)

        daily = self._daily_kwargs(calls)
        assert daily, "get_daily 必须被调用"
        assert all(kw.get("allow_online_repair") is False for kw in daily), (
            f"cache_only 必须禁在线修复, got {daily}"
        )
        capital = self._daily_kwargs(calls, "get_capital_flow")
        assert capital, "get_capital_flow 必须被调用"
        assert all(kw.get("allow_online_repair") is False for kw in capital), (
            f"cache_only 下资金流也禁在线修复, got {capital}"
        )

    def test_ticker_daily_non_cache_only_allows_online_repair(self, monkeypatch):
        scanner, calls = self._capturing_scanner(monkeypatch, cache_only=False)
        scanner.collect_ticker_data("000001.SZ", "2026-07-10", include_news=False)

        daily = self._daily_kwargs(calls)
        assert daily, "get_daily 必须被调用"
        assert all(kw.get("allow_online_repair") is True for kw in daily), (
            f"非 cache_only 允许在线修复, got {daily}"
        )
        capital = self._daily_kwargs(calls, "get_capital_flow")
        assert all(kw.get("allow_online_repair") is True for kw in capital), (
            f"非 cache_only 下资金流允许在线修复, got {capital}"
        )

    def test_shared_daily_cache_only_disables_online_repair(self, monkeypatch):
        scanner, calls = self._capturing_scanner(monkeypatch, cache_only=True)
        scanner.collect_shared_data("2026-07-10")

        shared_daily = [(stage, kw) for m, stage, kw in calls if m == "get_daily"]
        assert shared_daily, "shared 阶段 get_daily (000001.SH) 必须被调用"
        for stage, kw in shared_daily:
            assert stage == "shared"
            assert kw.get("code") == "000001.SH"
            assert kw.get("allow_online_repair") is False, (
                f"cache_only 下 shared 行情禁在线修复, got {kw}"
            )

    def test_shared_daily_non_cache_only_allows_online_repair(self, monkeypatch):
        scanner, calls = self._capturing_scanner(monkeypatch, cache_only=False)
        scanner.collect_shared_data("2026-07-10")

        shared_daily = [(stage, kw) for m, stage, kw in calls if m == "get_daily"]
        assert shared_daily
        for _stage, kw in shared_daily:
            assert kw.get("allow_online_repair") is True, (
                f"非 cache_only 下 shared 行情允许在线修复, got {kw}"
            )
