"""Autonomous market scanner — discovers hot sectors and stocks.

Design inspired by stock-money (IndigoBlueInChina) and quant-stock-selector:
1. Find hot sectors via capital flow / price strength
2. Get constituent stocks of hot sectors
3. Cross-reference with limit-up pool, northbound, dragon-tiger
4. Score by cross-channel confidence: stocks appearing in multiple hot
   sectors + limit-up boards + northbound interest = highest confidence

When scan_and_collect() is used, raw data (daily, capital_flow, news) is
fetched for top candidates during the scan pass, eliminating the need for
DataAgent to re-fetch the same data later.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypedDict

from ..core.vendor import timed_vendor_call
from .build_cache import ensure_scan_cache
from .scan_cleaning import clean_data_agent_raw as clean_raw_payload
from .news_text import enrich_news_full_text
from .trading_calendar import resolve_market_trade_date
from .vendor_router import (
    ensure_default_vendor_registration,
    get_vendor_impl,
    route_to_vendor,
)

logger = logging.getLogger(__name__)


def route_to_local_cache_only(method: str, **kwargs: Any) -> Any:
    """Resolve scan requests strictly from local cache implementations."""
    ensure_default_vendor_registration()
    impl = get_vendor_impl(method, "local_cache")
    if impl is None:
        raise RuntimeError(f"No local_cache implementation for {method}")
    return impl(**kwargs)


# v6.5.9: A 股 ETF 代码识别 (上海 5XXXXX / 深圳 1XXXXX, 与 console._collect_market_hotspot_data 注释一致)
# 用于 scanner streaming `end` 事件, 准确计算 etf_pool_size (而不是错用逐票总数 collected)
_ETF_CODE_RE = re.compile(r"^(51[0-9]{4}|15[0-9]{4}|16[0-9]{4}|18[0-9]{4})\.(SH|SZ)$")


def _is_etf_ticker(ticker: str | None) -> bool:
    """Return True if ``ticker`` looks like an A-share ETF code.

    Covers the major ETF families the scanner emits:
      * Shanghai ETFs  — 51XXXX / 56XXXX / 58XXXX (.SH)
      * Shenzhen ETFs  — 15XXXX / 16XXXX / 18XXXX (.SZ)

    Anything outside these prefixes (普通 A 股 / 港股 / 美股 / 加密货币)
    returns False so the data-gate "ETF 池" stat stays accurate.
    """
    if not ticker:
        return False
    return bool(_ETF_CODE_RE.match(ticker.upper()))


def _end_summary(
    results: list[Any],
    collected: int,
    ticker_data: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Compute the summary fields the data-gate UI consumes.

    Returns a dict with three keys, additive to whatever the caller already
    has in its ``end`` payload:
      * ``top_sectors_count`` — number of *distinct* sectors represented by
        the scan results (used for the "Top 板块" stat).
      * ``etf_pool_size``     — number of ETF tickers in the results
        (used for the "ETF 池" stat). Falls back to counting ETFs in
        ``ticker_data`` when ``results`` is empty.
      * ``collected``         — echo of the raw collected-tickers count, kept
        so existing frontend fallbacks keep working.

    The function is pure and side-effect-free, so it's safe to call from
    any of the early-return ``end`` paths in :meth:`MarketScanner.scan_streaming`.
    """
    sectors = {
        getattr(r, "sector", None) for r in results if getattr(r, "sector", None)
    }
    etf_in_results = sum(
        1 for r in results if _is_etf_ticker(getattr(r, "ticker", None))
    )
    if etf_in_results == 0 and ticker_data:
        etf_in_results = sum(1 for code in ticker_data.keys() if _is_etf_ticker(code))
    return {
        "top_sectors_count": len(sectors),
        "etf_pool_size": etf_in_results,
        "collected": collected,
    }


@dataclass
class ScanResult:
    ticker: str
    name: str
    source: str  # "hot_sector" | "limit_up" | "northbound" | "dragon_tiger" | "cross_sector"
    sector: str
    score: float
    reason: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ScanBundle:
    """Complete scan results with pre-collected raw data for top candidates.

    Shared data (market, sector_context, risk) is collected once.
    Per-ticker data (daily, capital_flow, news) is collected only for
    candidates that made the top-N cut.
    """

    trade_date: str
    results: list[ScanResult]
    shared_raw: ScanSharedRaw = field(default_factory=dict)
    ticker_data: dict[str, ScanTickerRaw] = field(default_factory=dict)
    route_trace: list[dict[str, Any]] = field(default_factory=list)

    def raw_for_ticker(self, ticker: str) -> dict[str, Any]:
        """Return the canonical raw payload consumed by DataAgent."""
        ticker_raw = self.ticker_data.get(ticker, {})
        return {
            "daily": ticker_raw.get("daily", []),
            "market": self.shared_raw.get("market", []),
            "sector_context": self.shared_raw.get("sector_context", []),
            "limit_up_summary": self.shared_raw.get("limit_up_summary", {}),
            "dragon_tiger": self.shared_raw.get("dragon_tiger", []),
            "market_breadth": self.shared_raw.get("market_breadth", {}),
            "capital_flow": ticker_raw.get("capital_flow", []),
            "news": ticker_raw.get("news", []),
            "risk": self.shared_raw.get("risk", {}),
            "route_trace": self.route_trace,
        }

    def package_for_ticker(self, ticker: str) -> ScanDataPackage:
        """Return scan-owned raw and cleaned payloads for DataAgent processing."""
        raw_payload = self.raw_for_ticker(ticker)
        return ScanDataPackage(
            raw_payload=raw_payload,
            cleaned_payload=MarketScanner.clean_data_agent_raw(raw_payload),
            route_trace=self.route_trace,
        )


@dataclass
class ScanDataPackage:
    """DataAgent input package produced by scan.

    Scan owns vendor fetching and deterministic cleaning. DataAgent consumes
    this package as an auditable processing input and does not reimplement
    either responsibility.
    """

    raw_payload: dict[str, Any]
    cleaned_payload: dict[str, Any]
    route_trace: list[dict[str, Any]] = field(default_factory=list)


class _ScorerEntry(TypedDict):
    """Internal accumulator for multi-channel scoring evidence."""

    name: str
    score: float
    sectors: list[str]
    sources: list[str]
    board_count: int
    reasons: list[str]


class ScanRiskRaw(TypedDict):
    st_status: list[str]
    suspended: list[str]
    delisting: list[str]


class ScanSharedRaw(TypedDict, total=False):
    market: list[dict[str, Any]]
    sector_context: list[dict[str, Any]]
    limit_up_summary: dict[str, Any]
    dragon_tiger: list[dict[str, Any]]
    market_breadth: dict[str, Any]
    risk: ScanRiskRaw


class ScanTickerRaw(TypedDict, total=False):
    daily: list[dict[str, Any]]
    capital_flow: list[dict[str, Any]]
    news: list[dict[str, Any]]


class MarketScanner:
    """Discover trending stocks through multi-channel scanning.

    Channels (in scoring order):
    1. Hot sector constituents (cross-sector = highest confidence)
    2. Limit-up pool details (momentum signal)
    3. Northbound top holdings (smart money signal)
    4. Dragon-tiger list (institutional signal)
    5. Short-term technical signals (MA trend, breakout, momentum — from local cache)
    """

    def __init__(
        self,
        top_sectors: int = 20,
        top_n: int = 20,
        base_candidates: int | None = None,
        per_sector_cap: int | None = None,
        *,
        data_mode: str | None = None,
        route_fn: Callable[..., Any] | None = None,
        cache_only: bool | None = None,
        auto_refresh_cache: bool | None = None,
        live_news_fallback: bool = False,
        collect_workers: int | None = None,
    ):
        self.top_sectors = top_sectors
        self.top_n = top_n
        self.base_candidates = min(base_candidates or 12, top_n)
        self.per_sector_cap = per_sector_cap or max(2, math.ceil(top_n / 3))
        self.data_mode = self._resolve_data_mode(
            data_mode=data_mode,
            cache_only=cache_only,
            auto_refresh_cache=auto_refresh_cache,
        )
        self._cache_only = self.data_mode != "live_fallback"
        self._auto_refresh_cache = self.data_mode == "background_build"
        self._live_news_fallback = live_news_fallback
        # 批次 2: ticker 级并发抓取 worker 数 (受 vendor_throttle 全局限流保护,
        # 并发只重叠网络等待, 不绕过供应商 min_interval)。默认 8, env 可调。
        # 2026-08-14: 4 → 8 (数据源提速; 限流是进程级全局, 并发安全)。
        self._collect_workers = collect_workers or int(
            os.environ.get("ATA_SCAN_COLLECT_WORKERS", "8")
        )
        self._route_fn = route_fn or (
            route_to_local_cache_only if self._cache_only else route_to_vendor
        )
        self._last_scan_context: dict[str, Any] = {}

    @staticmethod
    def _resolve_data_mode(
        *,
        data_mode: str | None,
        cache_only: bool | None,
        auto_refresh_cache: bool | None,
    ) -> str:
        """Resolve scanner data policy from explicit mode or legacy flags.

        Modes:
        - ``offline_strict``: local cache only, no refresh, no online repair.
        - ``live_fallback``: local cache first, then vendor router online fallback.
        - ``background_build``: local cache only after a startup/background cache build.
        """
        valid = {"offline_strict", "live_fallback", "background_build"}
        if data_mode is not None:
            if data_mode not in valid:
                raise ValueError(f"unknown data_mode: {data_mode}")
            expected_cache_only = data_mode != "live_fallback"
            expected_auto_refresh = data_mode == "background_build"
            if cache_only is not None and cache_only is not expected_cache_only:
                raise ValueError(
                    "cache_only conflicts with data_mode "
                    f"{data_mode!r}; omit cache_only or use {expected_cache_only}"
                )
            if (
                auto_refresh_cache is not None
                and auto_refresh_cache is not expected_auto_refresh
            ):
                raise ValueError(
                    "auto_refresh_cache conflicts with data_mode "
                    f"{data_mode!r}; omit auto_refresh_cache or use "
                    f"{expected_auto_refresh}"
                )
            return data_mode

        legacy_cache_only = True if cache_only is None else cache_only
        legacy_auto_refresh = (
            False if auto_refresh_cache is None else auto_refresh_cache
        )
        if not legacy_cache_only:
            return "live_fallback"
        if legacy_auto_refresh:
            return "background_build"
        return "offline_strict"

    def scan(
        self,
        trade_date: str | None = None,
        route_trace: list[dict[str, Any]] | None = None,
    ) -> list[ScanResult]:
        """Run full market scan and return ranked results.

        *route_trace* (optional) receives per-vendor attempts for the
        discovery phase, tagged with ``stage="discovery"``.
        """
        td = resolve_market_trade_date(trade_date)
        self._ensure_cache_ready(td)
        trace = [] if route_trace is None else route_trace
        scorer: dict[str, _ScorerEntry] = {}  # ticker -> accumulated evidence
        ctx: dict[str, Any] = {"trade_date": td}

        # Channel 1: Hot sectors → constituents (primary)
        self._scan_hot_sectors(td, scorer, ctx, trace)

        # Channel 2: Limit-up pool
        self._scan_limit_up(td, scorer, ctx, trace)

        # Channel 3: Northbound top holdings
        self._scan_northbound(td, scorer, ctx, trace)

        # Channel 4: Dragon-tiger
        self._scan_dragon_tiger(td, scorer, ctx, trace)

        # Channel 5: Short-term technical signals (from local cache, no API)
        self._scan_short_term_signals(td, scorer, ctx)

        self._last_scan_context = ctx

        # Build ranked results
        ranked = self._rank(scorer)
        return self._select_candidates(ranked, ctx)

    # ------------------------------------------------------------------
    # Channel scanners
    # ------------------------------------------------------------------

    def _scan_hot_sectors(
        self,
        td: str,
        scorer: dict[str, _ScorerEntry],
        ctx: dict[str, Any],
        route_trace: list[dict[str, Any]],
    ) -> None:
        """Find top sectors and their constituent stocks."""
        try:
            sectors = self._route_traced(
                "get_sector",
                route_trace,
                "discovery",
                top_n=self.top_sectors * 2,
                trade_date=td,
            )
        except Exception as exc:
            logger.warning("Sector scan failed: %s", exc)
            return

        if isinstance(sectors, str) or not sectors:
            return
        if isinstance(sectors, dict) and "error" in sectors:
            return

        sector_list = sectors if isinstance(sectors, list) else []
        hot_sectors = sector_list[: self.top_sectors]
        ctx["hot_sectors"] = hot_sectors

        # 2026-08-14 (数据源提速): sector 级并发抓取 constituents。各 sector
        # 互相独立, vendor 调用均经 call_with_vendor_guard / throttle_vendor,
        # 限流是进程级全局状态 (last_call_at 推进), 并发只重叠网络等待, 不
        # 破坏供应商 min_interval 保护。route_trace 是共享 list, append 在 GIL
        # 下原子。scorer 更新留在主线程串行做, 避免 dict 写入竞态。
        sector_meta: list[tuple[str, float, float]] = []
        for sector in hot_sectors:
            sector_name = sector.get("sector_name", "")
            if not sector_name:
                continue
            strength = float(sector.get("strength_score", 0) or 0)
            change_pct = float(sector.get("change_pct", 0) or 0)
            sector_meta.append((sector_name, strength, change_pct))

        constituents_by_sector: dict[str, list[dict[str, Any]]] = {}
        if len(sector_meta) <= 1:
            for sector_name, _strength, _change in sector_meta:
                try:
                    constituents = self._route_traced(
                        "get_sector_constituents",
                        route_trace,
                        "discovery",
                        sector_name=sector_name,
                        trade_date=td,
                    )
                except Exception:
                    constituents = None
                if isinstance(constituents, list):
                    constituents_by_sector[sector_name] = constituents
        else:
            workers = max(1, min(len(sector_meta), self._collect_workers))
            with ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="scan-sector"
            ) as pool:
                futures = {
                    pool.submit(
                        self._route_traced,
                        "get_sector_constituents",
                        route_trace,
                        "discovery",
                        sector_name=sector_name,
                        trade_date=td,
                    ): sector_name
                    for sector_name, _strength, _change in sector_meta
                }
                for fut in as_completed(futures):
                    sector_name = futures[fut]
                    try:
                        constituents = fut.result()
                    except Exception:
                        constituents = None
                    if isinstance(constituents, list):
                        constituents_by_sector[sector_name] = constituents

        for sector_name, strength, change_pct in sector_meta:
            constituents = constituents_by_sector.get(sector_name)
            if not constituents:
                continue

            for stock in constituents:
                code = str(stock.get("code", ""))
                if not code or not code[0].isdigit():
                    continue
                ticker = self._normalize_ticker(code)
                name = str(stock.get("name", ""))
                sector_score = min(strength * 0.3 + abs(change_pct) * 0.1, 4.0)

                if ticker not in scorer:
                    scorer[ticker] = {
                        "name": name,
                        "score": 0.0,
                        "sectors": [],
                        "sources": [],
                        "board_count": 0,
                        "reasons": [],
                    }
                scorer[ticker]["score"] += sector_score
                scorer[ticker]["sectors"].append(sector_name)
                if "hot_sector" not in scorer[ticker]["sources"]:
                    scorer[ticker]["sources"].append("hot_sector")

        # Cross-sector bonus: stocks in 2+ hot sectors get multiplied confidence
        for ticker, info in scorer.items():
            if len(info["sectors"]) >= 2:
                info["score"] *= 1.5
                info["sources"].append("cross_sector")
                info["reasons"].append(
                    f"出现在 {len(info['sectors'])} 个热点板块: {', '.join(info['sectors'][:3])}"
                )

    def _scan_limit_up(
        self,
        td: str,
        scorer: dict[str, _ScorerEntry],
        ctx: dict[str, Any],
        route_trace: list[dict[str, Any]],
    ) -> None:
        """Score stocks in the limit-up pool."""
        try:
            data = self._route_traced(
                "get_limit_up_tiers", route_trace, "discovery", trade_date=td
            )
        except Exception as exc:
            # 2026-08-05 (H7): 对齐 _scan_northbound 黄金标准, 把失败原因
            # 写入 ctx 供审计 (status="unavailable"), 不再静默 return.
            ctx["limit_up_status"] = {
                "status": "unavailable",
                "reason": str(exc),
            }
            logger.warning("Limit-up scan failed: %s", exc)
            return

        if not isinstance(data, dict):
            ctx["limit_up_status"] = {
                "status": "unavailable",
                "reason": "non-dict response",
            }
            return

        ctx["limit_up_summary"] = {
            "first_board": data.get("first_board", 0),
            "second_board": data.get("second_board", 0),
            "third_plus": data.get("third_plus", 0),
        }

        stocks = data.get("stocks", [])
        for stock in stocks:
            code = str(stock.get("code", ""))
            if not code or not code[0].isdigit():
                continue
            ticker = self._normalize_ticker(code)
            if ticker not in scorer:
                continue  # only bonus hot-sector stocks
            board = int(stock.get("board_count", 1))
            score = min(board * 1.5, 5.0)

            scorer[ticker]["score"] += score
            scorer[ticker]["board_count"] = max(scorer[ticker]["board_count"], board)
            if "limit_up" not in scorer[ticker]["sources"]:
                scorer[ticker]["sources"].append("limit_up")
            if board >= 2:
                scorer[ticker]["reasons"].append(f"{board}连板涨停")

    def _scan_northbound(
        self,
        td: str,
        scorer: dict[str, _ScorerEntry],
        ctx: dict[str, Any],
        route_trace: list[dict[str, Any]],
    ) -> None:
        """Score stocks with northbound net buying."""
        try:
            top10 = self._route_traced(
                "get_northbound_top10", route_trace, "discovery", trade_date=td
            )
        except Exception as exc:
            ctx["northbound_status"] = {
                "status": "unavailable",
                "reason": str(exc),
            }
            logger.info("Northbound scan unavailable: %s", exc)
            return

        if not isinstance(top10, list):
            ctx["northbound_status"] = {
                "status": "unavailable",
                "reason": "non-list response",
            }
            return

        ctx["northbound_top10"] = top10
        # 检测是否为回退数据 (来自前几日缓存)
        is_fallback = any(isinstance(s, dict) and "_fallback_date" in s for s in top10)
        ctx["northbound_status"] = {
            "status": "available",
            "record_count": len(top10),
            **(
                {"data_quality": "degraded", "note": "回退到前几日缓存"}
                if is_fallback
                else {}
            ),
        }

        for stock in top10:
            code = str(stock.get("code", ""))
            if not code or not code[0].isdigit():
                continue
            ticker = self._normalize_ticker(code)
            if ticker not in scorer:
                continue  # only bonus hot-sector stocks
            net_buy = float(stock.get("net_buy", 0) or 0)
            score = 2.0 if net_buy > 0 else 1.0

            scorer[ticker]["score"] += score
            if "northbound" not in scorer[ticker]["sources"]:
                scorer[ticker]["sources"].append("northbound")
            if net_buy > 0:
                scorer[ticker]["reasons"].append(f"北向净买入 {net_buy / 1e8:.1f}亿")

    def _scan_dragon_tiger(
        self,
        td: str,
        scorer: dict[str, _ScorerEntry],
        ctx: dict[str, Any],
        route_trace: list[dict[str, Any]],
    ) -> None:
        """Score stocks appearing on dragon-tiger list."""
        try:
            dt_list = self._route_traced(
                "get_dragon_tiger", route_trace, "discovery", trade_date=td
            )
        except Exception as exc:
            # 2026-08-05 (H7): 对齐 _scan_northbound 黄金标准, 把失败原因
            # 写入 ctx 供审计. 之前是静默 return, 4 channel 里 2 个 silent
            # failure (limit_up + dragon_tiger) 没人能区分.
            ctx["dragon_tiger_status"] = {
                "status": "unavailable",
                "reason": str(exc),
            }
            logger.warning("Dragon-tiger scan failed: %s", exc)
            return

        if not isinstance(dt_list, list):
            ctx["dragon_tiger_status"] = {
                "status": "unavailable",
                "reason": "non-list response",
            }
            return

        for stock in dt_list:
            code = str(stock.get("代码", stock.get("code", "")))
            if not code or not code[0].isdigit():
                continue
            ticker = self._normalize_ticker(code)
            if ticker not in scorer:
                continue  # only bonus hot-sector stocks
            score = 1.0  # supplementary signal only

            scorer[ticker]["score"] += score
            if "dragon_tiger" not in scorer[ticker]["sources"]:
                scorer[ticker]["sources"].append("dragon_tiger")

    def _scan_short_term_signals(
        self, td: str, scorer: dict[str, _ScorerEntry], ctx: dict[str, Any]
    ) -> None:
        """Score stocks using cached short-term technical signals.

        Reads from short_term_signals_{date}.json (computed by build_cache
        or compute_short_term_signals). Stocks with composite >= 60
        get a confidence bonus; stocks with composite <= 40 get a penalty.

        This channel uses only local cache — no API calls.
        """
        from pathlib import Path
        from ..config import config

        cache_dir = Path(config.get("results_dir")) / "local_cache"
        path = cache_dir / f"short_term_signals_{td}.json"
        if not path.exists():
            logger.debug("Short-term signal cache not found: %s", path)
            return

        try:
            import json

            data = json.loads(path.read_text("utf-8"))
        except Exception as exc:
            logger.warning("Failed to read short-term signals: %s", exc)
            return

        signals_data = data.get("signals", {})
        if not signals_data:
            return

        ctx_signals = {
            "signal_tickers": len(signals_data),
            "signal_top_bullish": [],
        }

        scored = 0
        for ticker, report in signals_data.items():
            composite = float(report.get("composite", 50))
            n_sig = int(report.get("n_signals", 0))

            if ticker not in scorer:
                continue

            if composite >= 60:
                bonus = (composite - 60) / 40 * 3.0  # 0~3分
                scorer[ticker]["score"] += bonus
                scorer[ticker]["sources"].append("short_term_signal")
                scorer[ticker]["reasons"].append(
                    f"短线信号 {composite:.0f}/100 ({n_sig}个信号共振)"
                )
                scored += 1
                if len(ctx_signals["signal_top_bullish"]) < 5:
                    ctx_signals["signal_top_bullish"].append(
                        f"{ticker}({composite:.0f})"
                    )
            elif composite <= 40:
                penalty = (40 - composite) / 40 * 1.5  # 0~1.5分
                scorer[ticker]["score"] = max(0, scorer[ticker]["score"] - penalty)
                scorer[ticker]["reasons"].append(f"短线信号偏弱 {composite:.0f}/100")

        # 只写当前 scan 的 ctx (scan() 末尾会把它赋给 _last_scan_context);
        # 直接写 self._last_scan_context 会把信号塞进上一次的 dict, 并发时互相覆盖。
        ctx["short_term_signals"] = ctx_signals
        logger.debug("Short-term signal scan: scored %d tickers from cache", scored)

    # ------------------------------------------------------------------
    # Ranking
    # ------------------------------------------------------------------

    def _rank(self, scorer: dict[str, _ScorerEntry]) -> list[ScanResult]:
        results: list[ScanResult] = []
        for ticker, info in scorer.items():
            sectors = info.get("sectors", [])
            sources = info.get("sources", [])
            primary_sector = sectors[0] if sectors else ""

            reason_parts: list[str] = []
            if "cross_sector" in sources:
                reason_parts.append(f"跨 {len(sectors)} 个热点板块")
            if "limit_up" in sources:
                reason_parts.append("涨停池")
            if "northbound" in sources:
                reason_parts.append("北向资金关注")
            if "dragon_tiger" in sources:
                reason_parts.append("龙虎榜活跃")
            for r in info.get("reasons", [])[:2]:
                if r not in reason_parts:
                    reason_parts.append(r)

            results.append(
                ScanResult(
                    ticker=ticker,
                    name=info.get("name", ""),
                    source="+".join(sources) if sources else "unknown",
                    sector=primary_sector,
                    score=round(info["score"], 1),
                    reason="; ".join(reason_parts) if reason_parts else "多信号共振",
                    extra={
                        "all_sectors": sectors,
                        "board_count": info.get("board_count", 0),
                    },
                )
            )

        results.sort(key=lambda r: r.score, reverse=True)
        return results

    def _select_candidates(
        self,
        ranked: list[ScanResult],
        ctx: dict[str, Any],
    ) -> list[ScanResult]:
        """Select a dynamic candidate pool with per-sector caps.

        Rules:
        - concentrated tape -> shrink candidate pool
        - broad tape -> widen candidate pool
        - always enforce a per-sector cap to avoid one-theme domination
        - penalize stocks with no daily cache data (BJ/unlisted)
        """
        if not ranked:
            return []

        # 过滤退市股和无格式代码
        filtered: list[ScanResult] = []
        for r in ranked:
            if "退" in r.name:
                continue
            if "." not in r.ticker:
                normalized = self._normalize_ticker(r.ticker)
                if normalized == r.ticker:
                    continue  # still has no suffix, skip
            # Penalize stocks without daily data: -4 points
            if not self._has_daily_cache(r.ticker):
                r.score = max(0, r.score - 4)
                r.reason = f"[无日线数据] {r.reason}"
            filtered.append(r)

        # Re-sort after penalty
        filtered.sort(key=lambda r: r.score, reverse=True)

        dynamic_limit = self._dynamic_candidate_limit(filtered, ctx)
        selected: list[ScanResult] = []
        sector_counts: dict[str, int] = {}

        for result in filtered:
            sector = result.sector or "未识别"
            if sector_counts.get(sector, 0) >= self.per_sector_cap:
                continue
            selected.append(result)
            sector_counts[sector] = sector_counts.get(sector, 0) + 1
            if len(selected) >= dynamic_limit:
                break

        return selected

    def _dynamic_candidate_limit(
        self,
        ranked: list[ScanResult],
        ctx: dict[str, Any],
    ) -> int:
        """Adjust candidate count based on breadth of leading sectors."""
        if not ranked:
            return 0

        distinct_sectors = {
            result.sector
            for result in ranked[: min(len(ranked), self.base_candidates)]
            if result.sector
        }
        hot_sectors = ctx.get("hot_sectors", [])
        strong_hot_count = sum(
            1
            for sector in hot_sectors
            if float(sector.get("strength_score", 0) or 0) >= 2.5
            or float(sector.get("change_pct", 0) or 0) >= 2.5
        )

        if len(distinct_sectors) <= 2 or strong_hot_count <= 2:
            return min(self.top_n, max(8, self.base_candidates - 2))
        if len(distinct_sectors) >= 5 or strong_hot_count >= 4:
            return min(self.top_n, self.base_candidates + 3)
        return min(self.top_n, self.base_candidates)

    @staticmethod
    def _fallback_to_sector_news(
        ticker: str,
        trade_date: str | None,
        sector_keyword: str | None = None,
        max_items: int = 5,
    ) -> list[dict[str, Any]]:
        """Tickers news 为空时, 多级兜底, 始终返回至少 1 条（实在没有就空数组）.

        兜底链 (按命中率从高到低):
        1. ticker 自己最近 N 天的 news (跨日期)
        2. trade_date 当天任意 sector_news/* 文件
        3. 上一交易日 sector_news 任意文件
        4. trade_date 当天任意 ticker news
        """
        from .local_cache import get_cached_sector_news, get_ticker_recent_news

        items: list[dict[str, Any]] = []

        # 1. ticker 自己最近 N 天的 news (跨日期) — 命中率最高
        if not items:
            items = get_ticker_recent_news(
                ticker, trade_date=trade_date, max_days_back=10, max_items=max_items
            )
            if items:
                logger.debug(
                    "_fallback_to_sector_news: ticker=%s 兜到自身历史 news %d 条",
                    ticker,
                    len(items),
                )

        # 2. sector_news/{trade_date}/* (按 sector_keyword 优先)
        if not items and sector_keyword:
            items = get_cached_sector_news(sector_keyword, trade_date=trade_date)

        # 3. sector_news/{trade_date}/* 任意板块 (真实缓存路径 results_dir/local_cache)
        if not items:
            from ..config import config

            base = Path(config.get("results_dir")) / "local_cache" / "sector_news"
            td_dir = base / (trade_date or "")
            if td_dir.is_dir():
                for fp in sorted(td_dir.glob("*.json"), reverse=True)[:3]:
                    try:
                        data = json.loads(fp.read_text(encoding="utf-8"))
                        if isinstance(data, list):
                            items.extend(data[: max_items - len(items)])
                        elif isinstance(data, dict) and "items" in data:
                            items.extend(
                                data.get("items", [])[: max_items - len(items)]
                            )
                    except Exception:
                        continue
                if items:
                    logger.debug(
                        "_fallback_to_sector_news: ticker=%s 兜到 sector_news/{td} %d 条",
                        ticker,
                        len(items),
                    )

        # 4. 退化到最近的 sector_news/<date> 目录 (ISO 目录名, 不得取未来日期)
        if not items:
            from ..config import config

            sector_root = (
                Path(config.get("results_dir")) / "local_cache" / "sector_news"
            )
            td = trade_date or datetime.now().date().isoformat()
            if sector_root.is_dir():
                dated_dirs = sorted(
                    (d for d in sector_root.iterdir() if d.is_dir() and d.name <= td),
                    reverse=True,
                )
                if dated_dirs:
                    for fp in sorted(dated_dirs[0].glob("*.json"), reverse=True)[:3]:
                        try:
                            data = json.loads(fp.read_text(encoding="utf-8"))
                            if isinstance(data, list):
                                items.extend(data[: max_items - len(items)])
                            elif isinstance(data, dict) and "items" in data:
                                items.extend(
                                    data.get("items", [])[: max_items - len(items)]
                                )
                        except Exception:
                            continue

        if items:
            # 标准化: 给每条加 source + code + 兜底标记
            for it in items[:max_items]:
                it.setdefault("source", it.get("data_source", "sector_news"))
                it.setdefault("code", ticker)
                it["_fallback"] = "sector_news"
        return items[:max_items]

    @staticmethod
    def _normalize_ticker(code: str) -> str:
        """Normalize a raw stock code to 000001.SZ format."""
        code = code.strip().upper()
        if "." in code:
            return code
        if code.startswith("6"):
            return f"{code}.SH"
        if code.startswith(("0", "3")):
            return f"{code}.SZ"
        if code.startswith(("8", "4", "920")):
            return f"{code}.BJ"
        return code

    @staticmethod
    def _has_daily_cache(ticker: str) -> bool:
        """Check if daily parquet cache exists for this ticker."""
        from pathlib import Path
        from ..config import config

        cache_dir = Path(config.get("results_dir")) / "local_cache" / "daily"
        path = cache_dir / f"{ticker.replace('.', '_')}.parquet"
        return path.exists()

    def format_results(self, results: list[ScanResult]) -> str:
        """Render scan results as a readable table."""
        if not results:
            return "未发现符合条件的强势股。"

        lines = [
            "## 市场扫描结果",
            "",
            f"共发现 **{len(results)}** 只候选标的:",
            "",
            "| # | 代码 | 名称 | 来源 | 板块 | 评分 | 理由 |",
            "|---|------|------|------|------|------|------|",
        ]
        for i, r in enumerate(results, 1):
            source_icon = {
                "cross_sector": "跨板",
                "hot_sector": "热板",
                "limit_up": "涨停",
                "northbound": "北向",
                "dragon_tiger": "龙虎",
                "short_term_signal": "信号",
            }
            src = "+".join(source_icon.get(s, s) for s in r.source.split("+")[:2])
            lines.append(
                f"| {i} | {r.ticker} | {r.name} | {src} | {r.sector[:12]} | {r.score:.1f} | {r.reason[:50]} |"
            )

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # LLM market summary
    # ------------------------------------------------------------------

    def summarize_with_llm(
        self,
        results: list[ScanResult],
        llm_client: Any | None = None,
    ) -> str:
        """Generate a markdown market analysis report using LLM.

        Uses scan results and the context data captured during scanning
        (hot sectors, limit-up stats, northbound flows) to produce a
        human-readable market narrative.

        Args:
            results: Ranked scan results from self.scan().
            llm_client: Optional pre-configured LLM client. Created on demand.

        Returns:
            Markdown string with sections: 市场情绪, 板块分析, 资金动向, 候选逻辑.
        """
        if not results:
            return ""

        ctx = self._last_scan_context
        prompt = self._build_summary_prompt(results, ctx)

        try:
            if llm_client is None:
                from ..llm.client import create_llm

                llm_client = create_llm()

            response = llm_client.chat(
                [
                    (
                        "system",
                        "你是个 A 股市场分析师。根据扫描数据给出简洁分析报告。"
                        "只返回纯 Markdown，不要有任何前缀或后缀解释。"
                        "只写结论和关键依据，引用实际数据。"
                        "字数控制在 300 字以内。",
                    ),
                    ("human", prompt),
                ],
                temperature=0.3,
                max_tokens=2000,
            )
            return str(response).strip()
        except Exception as exc:
            logger.warning("LLM market summary failed: %s", exc)
            return self._fallback_summary(results, ctx)

    def _build_summary_prompt(
        self,
        results: list[ScanResult],
        ctx: dict[str, Any],
    ) -> str:
        """Build the LLM prompt from scan results and context."""
        parts: list[str] = []

        # Hot sectors
        hot_sectors = ctx.get("hot_sectors", [])
        if hot_sectors:
            parts.append("## 今日热门板块")
            for s in hot_sectors[:8]:
                name = s.get("sector_name", "")
                pct = s.get("change_pct", 0)
                parts.append(f"- {name}: {pct:+.2f}%")

        # Limit-up summary
        lu = ctx.get("limit_up_summary", {})
        if lu:
            parts.append("")
            parts.append("## 涨停统计")
            parts.append(f"- 首板: {lu.get('first_board', 0)} 只")
            parts.append(f"- 二板: {lu.get('second_board', 0)} 只")
            parts.append(f"- 三板及以上: {lu.get('third_plus', 0)} 只")

        # Northbound top 10
        nb = ctx.get("northbound_top10", [])
        if nb:
            parts.append("")
            parts.append("## 北向资金十大成交")
            for s in nb[:10]:
                name = s.get("name", "")
                code = s.get("code", "")
                net = s.get("net_buy", 0) or 0
                direction = "买入" if net > 0 else "卖出"
                parts.append(f"- {code} {name}: {direction} {abs(net) / 1e8:.1f}亿")

        # Top candidates
        parts.append("")
        parts.append("## 扫描候选 (Top 10)")
        for i, r in enumerate(results[:10], 1):
            parts.append(
                f"{i}. **{r.ticker}** {r.name} | 评分 {r.score:.1f} | {r.reason}"
            )

        data_block = "\n".join(parts)

        return f"""根据以下 A 股市场扫描数据，生成一份简洁的市场分析报告。

{data_block}

请按以下结构输出 Markdown:

### 市场情绪
- 综合涨跌停比、连板高度、北向态度，判断今日市场温度（冰点/偏冷/正常/偏热/过热）
- 一句话总结

### 板块分析
- 今日领涨板块及可能驱动逻辑
- 板块轮动迹象（资金从哪流向哪）
- 是否有板块共振现象

### 资金动向
- 北向资金态度（积极/中性/谨慎）
- 主力资金偏好方向

### 候选逻辑
- 扫描评分体系的信号构成
- Top 候选的共性特征
- 需要关注的风险点

交易日期: {ctx.get("trade_date", "unknown")}"""

    def _fallback_summary(
        self,
        results: list[ScanResult],
        ctx: dict[str, Any],
    ) -> str:
        """Deterministic fallback when LLM is unavailable."""
        hot_sectors = ctx.get("hot_sectors", [])
        lu = ctx.get("limit_up_summary", {})
        nb = ctx.get("northbound_top10", [])

        lines = [
            "### 市场情绪",
            "",
            "> LLM 不可用，以下为基础数据汇总。",
            "",
        ]

        if hot_sectors:
            lines.append("### 热门板块")
            for s in hot_sectors[:5]:
                lines.append(
                    f"- {s.get('sector_name', '')}: {s.get('change_pct', 0):+.2f}%"
                )

        if lu:
            lines.append("")
            lines.append("### 涨停统计")
            lines.append(
                f"- 首板 {lu.get('first_board', 0)} / 二板 {lu.get('second_board', 0)} / 三板+ {lu.get('third_plus', 0)}"
            )

        if nb:
            lines.append("")
            lines.append("### 北向资金 Top 5")
            for s in nb[:5]:
                net = s.get("net_buy", 0) or 0
                lines.append(
                    f"- {s.get('name', '')}: 净{'买入' if net > 0 else '卖出'} {abs(net) / 1e8:.1f}亿"
                )

        lines.append("")
        lines.append("### Top 候选")
        for i, r in enumerate(results[:10], 1):
            lines.append(f"{i}. {r.ticker} {r.name} ({r.score:.1f}分) - {r.reason}")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # LLM review for scan results
    # ------------------------------------------------------------------

    def review_with_llm(
        self,
        results: list[ScanResult],
        llm_client: Any | None = None,
    ) -> str:
        """LLM review of scan results: risk check + quality assessment.

        Flags delisted stocks, sector concentration, signal quality.

        Returns a Markdown paragraph. Falls back to empty string.
        """
        if not results:
            return ""

        prompt = self._build_review_prompt(results)
        try:
            if llm_client is None:
                from ..llm.client import create_llm

                llm_client = create_llm()

            response = llm_client.chat(
                [
                    (
                        "system",
                        "你是量化交易系统里的扫描结果审计员。检查候选列表中的异常："
                        "退市股（名称含'退'）、信号质量、板块集中度。"
                        "只返回纯文本，300字以内，不加前缀。"
                        "如果没有问题可以返回空字符串。",
                    ),
                    ("human", prompt),
                ],
                temperature=0.1,
                max_tokens=800,
            )
            return str(response).strip()
        except Exception as exc:
            logger.debug("LLM review failed: %s", exc)
            return ""

    def _build_review_prompt(self, results: list[ScanResult]) -> str:
        """Build the LLM review prompt from scan results."""
        parts = ["以下为市场扫描候选列表，请检查风险和异常：", ""]
        parts.append(f"## Top 候选 ({len(results)} 只)")
        for i, r in enumerate(results[:15], 1):
            parts.append(
                f"{i}. {r.ticker} {r.name} 评分={r.score} 来源={r.source} 板块={r.sector} {r.reason}"
            )

        parts.append("")
        parts.append("## 检查清单")
        parts.append("1. 是否有名称含'退'的股票（退市不可交易）？")
        parts.append("2. Top 5 是否集中在单一板块（集中度风险）？")
        parts.append("3. 主要信号来源是啥（板块/涨停/龙虎榜/北向）？信号是否扎实？")
        parts.append("4. 有无明显异常（退市、停牌、成交量极低）？")
        parts.append("5. 综合评估：这批候选质量如何？")
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # Data collection (combined scan fetch + clean)
    # ------------------------------------------------------------------

    def collect_shared_data(
        self,
        trade_date: str,
        route_trace: list[dict[str, Any]] | None = None,
    ) -> ScanSharedRaw:
        """Collect market-wide data shared across all tickers.

        Returns a dict with keys matching the shared raw ScanDataPackage fields:
        market, sector_context, risk.
        """
        trace: list[dict[str, Any]] = []
        if route_trace is not None:
            trace = route_trace

        # 2026-08-14 (数据源提速): 8 个 shared 抓取相互独立, 并发执行重叠网络
        # 等待 (受 vendor_throttle 进程级限流保护, 同 vendor 仍按 min_interval
        # 串行, 不绕过保护)。结果按原始顺序收集, 语义与串行一致。
        shared_fetches: dict[str, Any] = {}

        def _fetch(method: str, **kwargs: Any) -> tuple[str, Any]:
            return method, self._safe_fetch(method, trace, stage="shared", **kwargs)

        tasks: list[tuple[str, dict[str, Any]]] = [
            (
                "get_daily",
                {
                    "code": "000001.SH",
                    "start_date": trade_date,
                    "end_date": trade_date,
                    "allow_online_repair": not self._cache_only,
                },
            ),
            ("get_sector", {"top_n": 20, "trade_date": trade_date}),
            ("get_limit_up_tiers", {"trade_date": trade_date}),
            ("get_dragon_tiger", {"trade_date": trade_date}),
            ("get_market_breadth", {"trade_date": trade_date}),
            ("get_st_status", {"trade_date": trade_date}),
            ("get_suspended", {"trade_date": trade_date}),
            ("get_delisting", {"trade_date": trade_date}),
        ]
        if len(tasks) > 1:
            with ThreadPoolExecutor(
                max_workers=min(len(tasks), 8), thread_name_prefix="scan-shared"
            ) as pool:
                futures = [
                    pool.submit(_fetch, method, **kwargs) for method, kwargs in tasks
                ]
                for fut in futures:
                    method, result = fut.result()
                    shared_fetches[method] = result
        else:
            for method, kwargs in tasks:
                method, result = _fetch(method, **kwargs)
                shared_fetches[method] = result

        market = shared_fetches.get("get_daily", [])
        sector_context = shared_fetches.get("get_sector", [])
        limit_up_summary = shared_fetches.get("get_limit_up_tiers", {})
        dragon_tiger = shared_fetches.get("get_dragon_tiger", [])
        market_breadth = shared_fetches.get("get_market_breadth", {})
        st_status = shared_fetches.get("get_st_status", [])
        suspended = shared_fetches.get("get_suspended", [])
        delisting = shared_fetches.get("get_delisting", [])

        return {
            "market": market if isinstance(market, list) else [],
            "sector_context": sector_context
            if isinstance(sector_context, list)
            else [],
            "limit_up_summary": limit_up_summary
            if isinstance(limit_up_summary, dict)
            else {},
            "dragon_tiger": dragon_tiger if isinstance(dragon_tiger, list) else [],
            "market_breadth": market_breadth
            if isinstance(market_breadth, dict)
            else {},
            "risk": {
                "st_status": st_status if isinstance(st_status, list) else [],
                "suspended": suspended if isinstance(suspended, list) else [],
                "delisting": delisting if isinstance(delisting, list) else [],
            },
        }

    def collect_ticker_data(
        self,
        ticker: str,
        trade_date: str,
        news_keyword: str | None = None,
        route_trace: list[dict[str, Any]] | None = None,
        fetch_news_full_text: bool = True,
        *,
        start_date: str | None = None,
        sector_keyword: str | None = None,
        include_capital_flow: bool = True,
        include_news: bool = True,
        prefer_cached_news: bool = True,
        allow_live_news: bool | None = None,
    ) -> ScanTickerRaw:
        """Collect per-ticker raw data: daily, capital_flow, enriched news.

        Returns the per-ticker raw portion of ScanDataPackage:
        daily, capital_flow, news.
        """
        trace: list[dict[str, Any]] = []
        if route_trace is not None:
            trace = route_trace

        # 2026-08-14 (数据源提速): daily 与 capital_flow 相互独立, 并发抓取
        # 重叠网络等待 (最多 2 线程, 避免过度并发冲击免费源; vendor 调用仍经
        # call_with_vendor_guard 进程级限流保护)。news 保持串行 — 它已有
        # lru_cache 去重 + enrich 内部并发, 且 cache 命中时纯本地读。
        def _fetch_daily() -> list[dict[str, Any]]:
            return self._safe_fetch(
                "get_daily",
                trace,
                stage="ticker",
                code=ticker,
                start_date=start_date,
                end_date=trade_date,
                allow_online_repair=not self._cache_only,
            )

        def _fetch_capital_flow() -> list[dict[str, Any]]:
            if not include_capital_flow:
                return []
            return self._safe_fetch(
                "get_capital_flow",
                trace,
                stage="ticker",
                code=ticker,
                start_date=start_date,
                end_date=trade_date,
                allow_online_repair=not self._cache_only,
            )

        if include_capital_flow:
            with ThreadPoolExecutor(
                max_workers=2, thread_name_prefix="scan-ticker-data"
            ) as pool:
                fut_daily = pool.submit(_fetch_daily)
                fut_cap = pool.submit(_fetch_capital_flow)
                daily = fut_daily.result()
                capital_flow = fut_cap.result()
        else:
            daily = _fetch_daily()
            capital_flow = []
        from .local_cache import get_cached_news

        news = []
        if include_news:
            if prefer_cached_news:
                news = get_cached_news(ticker, trade_date=trade_date)
                if news:
                    # 新闻命中缓存 → 不路由 get_news, 但审计要能看到该方法已覆盖
                    # (否则健康缓存场景下 ticker 阶段会误报"缺失 get_news").
                    trace.append(
                        {
                            "method": "get_news",
                            "vendor": "local_cache",
                            "status": "success",
                            "stage": "ticker",
                            "record_count": len(news),
                        }
                    )
            if not news and (
                self._live_news_fallback if allow_live_news is None else allow_live_news
            ):
                from .vendor_router import route_to_vendor

                news_route_fn = (
                    route_to_vendor
                    if self._route_fn is route_to_local_cache_only
                    else self._route_fn
                )
                try:
                    news = self._route_traced(
                        "get_news",
                        trace,
                        "ticker",
                        route_fn=news_route_fn,
                        code=ticker,
                        sector=sector_keyword,
                        keyword=news_keyword,
                        trade_date=trade_date,
                        # 2026-08-14 (数据源提速): 新闻源失败重试不会成功,
                        # 只拖慢 worker (曾实测拖到 17s+) → 同 vendor 不重试。
                        _retry_max=0,
                    )
                except Exception:
                    news = []
                if isinstance(news, dict):
                    news = []
            if not news and not prefer_cached_news:
                news = get_cached_news(ticker, trade_date=trade_date)
                if news:
                    trace.append(
                        {
                            "method": "get_news",
                            "vendor": "local_cache",
                            "status": "success",
                            "stage": "ticker",
                            "record_count": len(news),
                        }
                    )
            # v3.1: 兜底 — ticker 新闻空时, 从 sector_news 抓最近条目
            if not news:
                news = self._fallback_to_sector_news(ticker, trade_date, sector_keyword)
            if news_keyword and not news:
                logger.debug(
                    "No news for %s/%s during scan collection", ticker, trade_date
                )
        if fetch_news_full_text and isinstance(news, list) and news:
            news = enrich_news_full_text(news, source="scanner")

        return {
            "daily": daily if isinstance(daily, list) else [],
            "capital_flow": capital_flow if isinstance(capital_flow, list) else [],
            "news": news if isinstance(news, list) else [],
        }

    def collect_data_agent_raw(
        self,
        request: Any,
        route_trace: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Collect all raw inputs needed by DataAgent, owned by scan layer."""
        trace: list[dict[str, Any]] = []
        if route_trace is not None:
            trace = route_trace

        trade_date = request.normalized_trade_date()
        self._ensure_cache_ready(trade_date)
        end_date = request.normalized_end_date() or trade_date

        shared: ScanSharedRaw = {}
        if request.include_market:
            market = self._safe_fetch(
                "get_daily",
                trace,
                stage="shared",
                code="000001.SH",
                start_date=request.start_date or end_date,
                end_date=end_date,
                # 2026-08-13 (P2): 与 collect_shared_data 对齐 — 不传则
                # get_daily_local 默认 allow_online_repair=True, cache_only
                # 模式下缓存不足会静默联网 (违反确定性不变量 AGENTS.md §3.2)
                allow_online_repair=not self._cache_only,
            )
            shared["market"] = market if isinstance(market, list) else []
            limit_up_summary = self._safe_fetch(
                "get_limit_up_tiers", trace, stage="shared", trade_date=trade_date
            )
            dragon_tiger = self._safe_fetch(
                "get_dragon_tiger", trace, stage="shared", trade_date=trade_date
            )
            market_breadth = self._safe_fetch(
                "get_market_breadth", trace, stage="shared", trade_date=trade_date
            )
            shared["limit_up_summary"] = (
                limit_up_summary if isinstance(limit_up_summary, dict) else {}
            )
            shared["dragon_tiger"] = (
                dragon_tiger if isinstance(dragon_tiger, list) else []
            )
            shared["market_breadth"] = (
                market_breadth if isinstance(market_breadth, dict) else {}
            )
        else:
            shared["market"] = []
            shared["limit_up_summary"] = {}
            shared["dragon_tiger"] = []
            shared["market_breadth"] = {}

        if request.include_sector_context:
            sector_context = self._safe_fetch(
                "get_sector",
                trace,
                stage="shared",
                top_n=request.sector_top_n,
                trade_date=trade_date,
            )
            shared["sector_context"] = (
                sector_context if isinstance(sector_context, list) else []
            )
        else:
            shared["sector_context"] = []

        if request.include_risk:
            st_status = self._safe_fetch(
                "get_st_status", trace, stage="shared", trade_date=trade_date
            )
            suspended = self._safe_fetch(
                "get_suspended", trace, stage="shared", trade_date=trade_date
            )
            delisting = self._safe_fetch(
                "get_delisting", trace, stage="shared", trade_date=trade_date
            )
            shared["risk"] = {
                "st_status": self._risk_value("get_st_status", st_status, trace),
                "suspended": self._risk_value("get_suspended", suspended, trace),
                "delisting": self._risk_value("get_delisting", delisting, trace),
            }
        else:
            shared["risk"] = {"st_status": [], "suspended": [], "delisting": []}

        ticker_raw = self.collect_ticker_data(
            request.ticker,
            end_date,
            request.news_keyword,
            trace,
            request.fetch_news_full_text,
            start_date=request.start_date,
            sector_keyword=request.sector_keyword,
            include_capital_flow=request.include_capital_flow,
            include_news=request.include_news,
            prefer_cached_news=False,
            allow_live_news=True,
        )

        return {
            **shared,
            **ticker_raw,
            "route_trace": trace,
        }

    def collect_data_agent_package(
        self,
        request: Any,
        route_trace: list[dict[str, Any]] | None = None,
    ) -> ScanDataPackage:
        """Collect and clean the complete DataAgent input package.

        This is the canonical scan -> DataAgent seam:
        - scan fetches vendor/cache/news inputs
        - scan normalizes and cleans them
        - DataAgent only processes the cleaned structure into factors/events/payloads
        """
        trace: list[dict[str, Any]] = []
        if route_trace is not None:
            trace = route_trace
        raw_payload = self.collect_data_agent_raw(request, trace)
        return ScanDataPackage(
            raw_payload=raw_payload,
            cleaned_payload=self.clean_data_agent_raw(raw_payload),
            route_trace=trace,
        )

    @staticmethod
    def clean_data_agent_raw(raw_payload: dict[str, Any]) -> dict[str, Any]:
        """Clean raw data for DataAgent; scan owns this stage."""
        return clean_raw_payload(
            raw_payload, now_fn=lambda: datetime.now(timezone.utc).isoformat()
        )

    @staticmethod
    def _risk_value(
        method: str, value: Any, route_trace: list[dict[str, Any]]
    ) -> list[Any] | dict[str, Any]:
        if isinstance(value, list):
            for attempt in reversed(route_trace):
                if attempt.get("method") == method and attempt.get("status") == "error":
                    return {"error": attempt.get("error", "unknown"), "method": method}
            return value
        return value if isinstance(value, dict) else []

    # ------------------------------------------------------------------
    # Streaming variant (for SSE progress UI)
    # ------------------------------------------------------------------

    def scan_streaming(
        self,
        trade_date: str | None = None,
        top_n: int | None = None,
        news_keyword: str | None = None,
        fetch_news_full_text: bool = False,
        live_news: bool = False,
    ):
        """Yield progress events for SSE consumption.

        The shape is intentionally simple: ``{event, phase, ticker, ...}``.
        The front-end (``console.js``) renders the timeline from this stream
        without re-implementing the scan loop.

        Event taxonomy:
          * ``start``                  — emitted once at the very top
          * ``phase_start``/``phase_end`` — coarse scan / shared phases
          * ``ticker_start``/``ticker_end`` — per-candidate row
          * ``error``                  — phase-level failure (carries ``message``)
          * ``end``                    — final summary

        The generator is best-effort: if a phase raises, we still emit an
        ``end`` so the UI can settle.
        """
        import time as _time

        try:
            td = resolve_market_trade_date(trade_date)
        except Exception as exc:  # pragma: no cover - calendar failure is rare
            yield {
                "event": "error",
                "phase": "resolve_date",
                "message": f"resolve_market_trade_date failed: {exc}",
            }
            yield {
                "event": "end",
                "trade_date": str(trade_date),
                "results": 0,
                **_end_summary([], 0),
            }
            return

        started = _time.perf_counter()
        yield {
            "event": "start",
            "trade_date": td,
            "phase": "scanning",
            "started_at": _time.time(),
        }

        results: list[ScanResult] = []
        try:
            yield {"event": "phase_start", "phase": "scan"}
            results = self.scan(td) or []
            yield {
                "event": "phase_end",
                "phase": "scan",
                "candidates": len(results),
                "elapsed_ms": round((_time.perf_counter() - started) * 1000, 2),
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("scan_streaming: scan phase failed: %s", exc)
            yield {
                "event": "error",
                "phase": "scan",
                "message": f"scan phase failed: {exc}",
            }
            yield {
                "event": "end",
                "trade_date": td,
                "results": 0,
                "elapsed_ms": round((_time.perf_counter() - started) * 1000, 2),
                **_end_summary([], 0),
            }
            return

        if not results:
            yield {
                "event": "end",
                "trade_date": td,
                "results": 0,
                "elapsed_ms": round((_time.perf_counter() - started) * 1000, 2),
                **_end_summary([], 0),
            }
            return

        # Phase 2 — shared data collection
        try:
            yield {"event": "phase_start", "phase": "collect_shared"}
            route_trace: list[dict[str, Any]] = []
            # The shared bundle is intentionally not bound here: the SSE
            # consumer only needs the per-method route_trace to render
            # the "channels used" summary. Holding the bundle in memory
            # would balloon SSE payloads for no UI benefit.
            self.collect_shared_data(td, route_trace)
            yield {
                "event": "phase_end",
                "phase": "collect_shared",
                "channels": sorted({row.get("method", "") for row in route_trace}),
                "route_attempts": len(route_trace),
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("scan_streaming: shared phase failed: %s", exc)
            yield {
                "event": "error",
                "phase": "collect_shared",
                "message": f"shared phase failed: {exc}",
            }
            # No per-ticker collection if shared failed: data is incoherent
            yield {
                "event": "end",
                "trade_date": td,
                "results": len(results),
                "collected": 0,
                "elapsed_ms": round((_time.perf_counter() - started) * 1000, 2),
                **_end_summary(results, 0),
            }
            return

        # Phase 3 — per-ticker collection
        # 2026-08-14 (数据源提速): 原串行逐票收集 → 并发收集 (受 vendor_throttle
        # 进程级限流保护)。事件流保持原始顺序: 先发所有 ticker_start, 并发抓取
        # 完成后按 candidates 顺序补发 ticker_end — 前端 scan-progress.js 只把
        # ticker 事件当计数器用, 不依赖交错顺序。
        limit = top_n or self.top_n
        total = min(len(results), limit)
        ticker_trace: list[dict[str, Any]] = []
        targets = results[:limit]

        for i, r in enumerate(targets):
            yield {
                "event": "ticker_start",
                "ticker": r.ticker,
                "name": r.name,
                "sector": r.sector,
                "score": r.score,
                "index": i,
                "total": total,
            }

        outcomes: list[tuple[ScanResult, dict[str, Any]]] = []
        if targets:
            workers = max(1, min(len(targets), self._collect_workers))
            with ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="scan-stream-ticker"
            ) as pool:
                futures = [
                    pool.submit(
                        self.collect_ticker_data,
                        r.ticker,
                        td,
                        news_keyword,
                        ticker_trace,
                        fetch_news_full_text,
                        allow_live_news=live_news,
                    )
                    for r in targets
                ]
                for fut, r in zip(futures, targets):
                    try:
                        outcomes.append((r, fut.result()))
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "scan_streaming: ticker %s failed: %s", r.ticker, exc
                        )
                        outcomes.append((r, {}))

        for i, (r, ticker_data) in enumerate(outcomes):
            if ticker_data:
                yield {
                    "event": "ticker_end",
                    "ticker": r.ticker,
                    "name": r.name,
                    "status": "ok",
                    "data_keys": sorted(ticker_data.keys()),
                    "daily_count": len(ticker_data.get("daily") or []),
                    "news_count": len(ticker_data.get("news") or []),
                }
            else:
                yield {
                    "event": "ticker_end",
                    "ticker": r.ticker,
                    "name": r.name,
                    "status": "error",
                    "error": "collection failed",
                }

        yield {
            "event": "end",
            "trade_date": td,
            "results": len(results),
            "collected": total,
            "route_attempts": len(ticker_trace),
            "elapsed_ms": round((_time.perf_counter() - started) * 1000, 2),
            **_end_summary(results, total),
        }

    def scan_and_collect(
        self,
        trade_date: str | None = None,
        top_n: int | None = None,
        news_keyword: str | None = None,
        fetch_news_full_text: bool = False,
        live_news: bool = True,
    ) -> ScanBundle:
        """Scan for hot stocks and collect raw data for top candidates in one pass.

        Shared data (market index, sector context, risk lists) is fetched once.
        Per-ticker data (daily OHLCV, capital flow, news) is fetched only for
        the top-N ranked candidates.

        Returns a ScanBundle ready to feed into DataAgent.run_with_raw().
        """
        td = resolve_market_trade_date(trade_date)
        self._ensure_cache_ready(td)
        limit = top_n or self.top_n
        route_trace: list[dict[str, Any]] = []

        # Phase 1: scan (lightweight discovery)
        results = self.scan(td, route_trace=route_trace)

        if not results:
            return ScanBundle(trade_date=td, results=[], route_trace=route_trace)

        # Phase 2: collect shared data once
        shared = self.collect_shared_data(td, route_trace)

        # Phase 3: collect per-ticker data for top candidates
        # 批次 2: 串行 → 并发 (ThreadPoolExecutor)。vendor 调用都经
        # ``call_with_vendor_guard`` / ``throttle_vendor``, 限流是进程级
        # 全局状态 (last_call_at 推进), 并发只重叠网络等待, 不破坏供应商
        # min_interval 保护。``route_trace`` 是共享 list, append 在 GIL 下
        # 原子, 顺序不做保证 (audit 只看 vendor/status/record_count)。
        ticker_data: dict[str, ScanTickerRaw] = {}
        targets = list(results[:limit])
        workers = max(1, min(len(targets), self._collect_workers))
        if workers <= 1:
            for r in targets:
                logger.info("Collecting data for %s %s", r.ticker, r.name)
                ticker_data[r.ticker] = self.collect_ticker_data(
                    r.ticker,
                    td,
                    news_keyword,
                    route_trace,
                    fetch_news_full_text,
                    allow_live_news=live_news,
                )
        else:
            with ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="scan-collect"
            ) as pool:
                futures = {
                    pool.submit(
                        self.collect_ticker_data,
                        r.ticker,
                        td,
                        news_keyword,
                        route_trace,
                        fetch_news_full_text,
                        allow_live_news=live_news,
                    ): r
                    for r in targets
                }
                for fut in as_completed(futures):
                    r = futures[fut]
                    try:
                        ticker_data[r.ticker] = fut.result()
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "Collecting data for %s %s failed: %s",
                            r.ticker,
                            r.name,
                            exc,
                        )

        return ScanBundle(
            trade_date=td,
            results=results,
            shared_raw=shared,
            ticker_data=ticker_data,
            route_trace=route_trace,
        )

    def _ensure_cache_ready(self, trade_date: str) -> None:
        if not self._cache_only or not self._auto_refresh_cache:
            return
        try:
            ensure_scan_cache(trade_date, compute_signals=True)
        except Exception as exc:
            logger.warning(
                "Startup cache refresh failed for %s; scan will use existing local cache only: %s",
                trade_date,
                exc,
            )

    def _safe_fetch(
        self,
        method: str,
        route_trace: list[dict[str, Any]],
        *,
        stage: str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Call route_to_vendor with timing and error tracking.

        Trace rows appended by this call get tagged with *stage* (e.g.
        "shared"/"ticker") so the console audit can bucket per-method
        coverage per pipeline stage.
        """
        start = len(route_trace)
        try:
            result, elapsed_ms = timed_vendor_call(
                method,
                route_trace=route_trace,
                route_fn=self._route_fn,
                **kwargs,
            )
            record_count = len(result) if isinstance(result, list) else None
            logger.debug(
                "Fetched %s in %.0fms (%d records)",
                method,
                elapsed_ms,
                record_count or 0,
            )
            return result
        except Exception as exc:
            logger.warning("Fetch %s failed: %s", method, exc)
            if route_trace is not None:
                route_trace.append(
                    {
                        "method": method,
                        "status": "error",
                        "error": str(exc),
                    }
                )
            return []
        finally:
            if stage and route_trace is not None:
                for row in route_trace[start:]:
                    row.setdefault("stage", stage)

    def _route_traced(
        self,
        method: str,
        route_trace: list[dict[str, Any]],
        stage: str,
        *,
        route_fn: Callable[..., Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        """Route call recorded into the trace with a stage tag; re-raises.

        Unlike :meth:`_safe_fetch` this does not swallow exceptions — scan
        channels keep their own try/except so failures are still reported in
        the scan context (e.g. ``ctx["northbound_status"]``).
        """
        start = len(route_trace)
        fn = route_fn if route_fn is not None else self._route_fn
        try:
            result, _elapsed = timed_vendor_call(
                method,
                route_trace=route_trace,
                route_fn=fn,
                **kwargs,
            )
            return result
        finally:
            for row in route_trace[start:]:
                row.setdefault("stage", stage)
