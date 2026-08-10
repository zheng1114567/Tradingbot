#!/usr/bin/env python
"""One-shot: build local data cache from efinance + baostock.

Saves to data/results/local_cache/ so the scanner works offline.
Run once when network is available, then scan without API calls.

Usage:
  python -m advanced_trading_agent.data_agent.build_cache
  python -m advanced_trading_agent.data_agent.build_cache --date 2026-07-10
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import threading as _threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ..config import config
from ..core.atomic_write import atomic_write_text
from .daily_store import DailyStore
from .news_text import is_noise_news_record
from .trading_calendar import resolve_market_trade_date
from .vendor_router import ensure_default_vendor_registration, get_vendor_impl

logger = logging.getLogger(__name__)
_SAFE_PATH_PART = re.compile(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]+")

# 2026-08-14 (web 卡死修复): _daily_file_covers 进程级结果缓存 —
# key=(路径, mtime_ns), 30s 内同文件不重扫。health 端点每次全目录扫描
# 5799 个 parquet 曾冻结事件循环 37s, 缓存后同一目录二次扫描几乎零成本。
_DAILY_COVER_CACHE: dict[tuple[str, int], bool] = {}
_DAILY_COVER_CACHE_MAX = 20000

# BaoStock session is shared across the process (login once, reuse for the
# rest of the interpreter lifetime). The single socket is not safe for
# concurrent access, so multi-ticker fetches serialize through a private lock
# while still benefiting from parallel I/O for unrelated work (e.g. file
# writes). Concurrent ticker downloads are dispatched via a small
# ThreadPoolExecutor but the actual BaoStock calls inside the worker run
# under the per-ticker lock.
try:
    from .collector import _ensure_baostock_session  # type: ignore
except ImportError:  # pragma: no cover - collector import failure is non-fatal here
    _ensure_baostock_session = None  # type: ignore
_BAOSTOCK_CALL_LOCK = _threading.Lock()
_BAOSTOCK_WORKERS = 4


def _vendor_jitter(min_seconds: float = 0.8, max_seconds: float = 2.0) -> None:
    import random

    time.sleep(random.uniform(min_seconds, max_seconds))


# 2026-08-08: board index probe 并发抓取. efinance session 是 requests.Session
# (线程安全 + 连接池), get_belong_board 可安全并发. 串行版 89 只 × jitter 1.4s
# ≈ 2 分钟; 并发 8 线程 < 20 秒. 反爬风险用总并发上限 + 失败重试兑底。
_BOARD_WORKERS = 8


# 板块成分股探针: 分散覆盖各行业龙头的稳定样本 (89 只)
_BOARD_PROBE_CODES: list[str] = [
    "000001",
    "000002",
    "000858",
    "002415",
    "300750",
    "600519",
    "601398",
    "600036",
    "000333",
    "002594",
    "300059",
    "600030",
    "601857",
    "688981",
    "000725",
    "002230",
    "600276",
    "601318",
    "000651",
    "603259",
    "600900",
    "300124",
    "601012",
    "600104",
    "000568",
    "002475",
    "300433",
    "600809",
    "002714",
    "300498",
    "600585",
    "000063",
    "688111",
    "601899",
    "600050",
    "002352",
    "300015",
    "600887",
    "601088",
    "600028",
    "000792",
    "600941",
    "600000",
    "600016",
    "600031",
    "600048",
    "600085",
    "600111",
    "600150",
    "600196",
    "600309",
    "600406",
    "600436",
    "600438",
    "600570",
    "600588",
    "600690",
    "600703",
    "600745",
    "600837",
    "600893",
    "601006",
    "601111",
    "601166",
    "601328",
    "601668",
    "601939",
    "603160",
    "603288",
    "603501",
    "603986",
    "688008",
    "688012",
    "688036",
    "688126",
    "688169",
    "688187",
    "000066",
    "000876",
    "000895",
    "002007",
    "002049",
    "002142",
    "002241",
    "002271",
    "002304",
    "002460",
    "300003",
    "300347",
    "300760",
]


def build(
    trade_date: str | None = None,
    output_dir: str | None = None,
    days_back: int = 60,
    compute_signals: bool = True,
    refresh_news: bool = True,
    force_news: bool = False,
    prune_days: int | None = None,
) -> Path:
    """Build complete local cache. Returns path to cache directory."""
    # 2026-08-10 (未来数据污染): 拒绝未来交易日 — 此前用 resolve_market_trade_date
    # 不校验未来, build_cache --date 2026-09-01 会生成未来缓存 (并发评估会话曾
    # 构建 86 个 8/13/9/1 未来工件 → 圆桌可能读到"标着未来日期实为旧数据"的
    # 错位数据)。effective_data_trade_date 对未来抛 FutureDateError。
    if trade_date:
        from .trading_calendar import effective_data_trade_date

        effective_data_trade_date(trade_date)
    # 2026-08-08: 交易日归一 — 非交易日 (周末/节假日) 调 build 时, 供应商返回
    # 的是最近交易日数据, 若按传入日期写文件名会生成"日期错位"的重复文件
    # (实测 sector_ranking_2026-08-02.json 与 07-31 hash 相同 → 轮动历史污染)。
    td = resolve_market_trade_date(trade_date)
    cache_dir = Path(output_dir or config.get("results_dir")) / "local_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    if _cache_ready(cache_dir, td):
        logger.info("=== Local cache hit for %s → %s ===", td, cache_dir)
        cache_risk_snapshot(td, output_dir=str(cache_dir.parent))
        if compute_signals:
            _safe_run_signal_computation(cache_dir, td)
        if refresh_news:
            try:
                _cache_batch_news(cache_dir, td, force=force_news)
            except Exception as exc:  # pragma: no cover - network dependent
                logger.warning("news batch failed (best-effort): %s", exc)
        _print_cache_gaps(cache_dir, td)
        _safe_prune_cache(cache_dir, prune_days)
        _print_summary(cache_dir)
        return cache_dir

    logger.info("=== Building local cache for %s → %s ===", td, cache_dir)
    gaps = _cache_gaps(cache_dir, td)
    if gaps:
        logger.info("Cache gaps before build: %s", ", ".join(gaps))

    # 每个 eod 采集步骤 best-effort: 单供应商失败不中断整个 build
    # (否则 baostock/efinance 网络异常会让 api_cache_refresh 500 → 前端“刷新失败”)
    # 1. Board index (sector → stocks) via efinance
    try:
        board_index = _cache_board_index(cache_dir)
        logger.info(
            "Board index: %d sectors, %d stock-sector pairs",
            len(board_index),
            sum(len(v) for v in board_index.values()),
        )
    except Exception as exc:  # pragma: no cover - network dependent
        logger.warning("board_index failed (best-effort): %s", exc)
        board_index = {}

    # 2. Sector ranking — 2026-08-10 (a-stock-data 调研落地): **优先成分股
    # 日线聚合** (mootdx 全市场 daily 离线可算, 口径统一, 任意历史日可算),
    # efinance 实时仅作兜底 (efinance 只给当天、无历史)。
    try:
        sector_ranking = _cache_sector_ranking_from_daily(cache_dir, board_index, td)
        if not sector_ranking:
            sector_ranking = _cache_sector_ranking(cache_dir, board_index, td)
    except Exception as exc:  # pragma: no cover - network dependent
        logger.warning("sector_ranking failed (best-effort): %s", exc)
        try:
            sector_ranking = _cache_sector_ranking_from_daily(
                cache_dir, board_index, td
            )
        except Exception:
            sector_ranking = []
    logger.info("Sector ranking: %d sectors ranked", len(sector_ranking))
    # 2026-08-10: 补最近 10 个自然日缺失的板块排名 (成分股聚合) — 让
    # get_sector_rotation 历史日有数据 (用户诉求"全日线可被板块运算")。
    try:
        _backfill_sector_ranking_from_daily(cache_dir, board_index, td)
    except Exception as exc:  # noqa: BLE001 - 补历史 best-effort
        logger.warning("sector_ranking backfill failed (best-effort): %s", exc)

    # 2.5 Hot sector constituents via efinance (for sector_resonance signal matching)
    try:
        _cache_hot_sector_constituents(cache_dir, td)
    except Exception as exc:  # pragma: no cover - network dependent
        logger.warning("hot_sector_constituents failed (best-effort): %s", exc)

    # 3. Industry map via baostock (best-effort)
    try:
        _cache_industry_map(cache_dir)
    except Exception as exc:  # pragma: no cover - network dependent
        logger.warning("industry_map failed (best-effort): %s", exc)

    # 4. Daily data snapshot for top stocks via baostock (best-effort)
    try:
        _cache_daily_snapshot(cache_dir, board_index, td, days_back=days_back)
    except Exception as exc:  # pragma: no cover - network dependent
        logger.warning("daily_snapshot failed (best-effort): %s", exc)

    # 4.5 ETF spot + 活跃 ETF 日线预拉 (best-effort)
    # 2026-08-08 (拿数据更全): 圆桌 SectorETFSelector 依赖 ETF spot (选池) 与
    # ETF daily (趋势质量); build 前不预拉 → 每次圆桌实时拉 akshare 全市场
    # spot + ETF 日线, 慢且限流。预拉后 local_cache 命中秒读。
    try:
        _cache_etf_data(cache_dir, td, days_back=days_back)
        # 2026-08-10 (e2e 8.10): 候选 ETF 日线补齐 — build 同步拉成交额 Top 300
        # (覆盖常用候选), 全量 1571 由 DataAgent sync 工具后台补 (腾讯 ~1s/只)。
        try:
            _cache_full_market_etf_daily(cache_dir, td, days_back=days_back, limit=300)
        except Exception as exc:  # noqa: BLE001 - best-effort
            logger.warning("full-market ETF daily failed (best-effort): %s", exc)
    except Exception as exc:  # pragma: no cover - network dependent
        logger.warning("etf_data failed (best-effort): %s", exc)

    # 5. Dragon-tiger via efinance
    try:
        _cache_dragon_tiger(cache_dir, td)
    except Exception as exc:  # pragma: no cover - network dependent
        logger.warning("dragon_tiger failed (best-effort): %s", exc)

    # 6. Limit-up pool via akshare
    try:
        _cache_limit_up(cache_dir, td)
    except Exception as exc:  # pragma: no cover - network dependent
        logger.warning("limit_up failed (best-effort): %s", exc)

    # 7. Risk snapshot. This is cheap and makes offline scans auditable.
    try:
        cache_risk_snapshot(td, output_dir=str(cache_dir.parent))
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("risk_snapshot failed (best-effort): %s", exc)

    # 7.5 Northbound proxy from daily cache (top turnover stocks).
    try:
        _cache_northbound_proxy(cache_dir, td)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("northbound proxy failed (best-effort): %s", exc)

    # 7.6 Sector valuation (2026-08-12: 东财免费不限额为第一源, tushare 兜底).
    try:
        _cache_sector_valuation(cache_dir, td)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("sector valuation failed (best-effort): %s", exc)

    # 7.7 板块级主力净流入缓存 (东财 push2delay/push2, 免费无 key).
    # 2026-08-12: get_moneyflow 在线可用, 但历史交易日需要落盘缓存才能
    # 支撑"资金流入但板块没涨"背离筛选 (Market Agent tier1 注入)。
    try:
        _cache_moneyflow(cache_dir, td)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("moneyflow cache failed (best-effort): %s", exc)

    # 8. Compute short-term signals from cached data (batch mode)
    if compute_signals:
        _safe_run_signal_computation(cache_dir, td)

    # 9. Pre-cache news for top signal candidates + hot sectors
    if refresh_news:
        _cache_batch_news(cache_dir, td, force=force_news)

    logger.info("=== Cache complete: %s ===", cache_dir)
    _print_cache_gaps(cache_dir, td)
    _safe_prune_cache(cache_dir, prune_days)
    _print_summary(cache_dir)

    # ADR-0035: outcome resolver hookup — EOD build 完成后结算 pending decisions。
    # 异常吞掉, 不阻塞 build_cache 主流程.
    _safe_run_outcome_resolver(cache_dir)
    # ADR-0037: reflection writer hookup — outcome 已结算的 decision 写 LLM lesson.
    _safe_run_reflection_writer(cache_dir)

    return cache_dir


def _safe_run_outcome_resolver(cache_dir: Path) -> None:
    """ADR-0035: build_cache 末尾调一次 outcome_resolver。异常吞。"""
    try:
        from ..agents.memory_agent import MemoryStore
        from ..agents.outcome_resolver import resolve_pending_outcomes
        from .daily_store import DailyStore

        mem = MemoryStore()
        if mem._path is None:
            logger.info("outcome_resolver: memory_path not configured, skip")
            return
        ds = DailyStore(cache_dir=cache_dir)
        summary = resolve_pending_outcomes(mem, daily_store=ds)
        logger.info(
            "outcome_resolver: resolved=%d errors=%d",
            summary.resolved,
            len(summary.errors),
        )
        if summary.errors:
            for e in summary.errors[:5]:
                logger.warning("outcome_resolver error: %s", e)
    except Exception as exc:  # pragma: no cover - best-effort
        logger.warning("outcome_resolver failed (best-effort): %s", exc)


def _safe_run_reflection_writer(cache_dir: Path) -> None:
    """ADR-0037: build_cache 末尾调一次 reflection_writer。异常吞。"""
    try:
        from ..agents.memory_agent import MemoryStore
        from ..agents.reflection_writer import write_reflections

        mem = MemoryStore()
        if mem._path is None:
            logger.info("reflection_writer: memory_path not configured, skip")
            return
        summary = write_reflections(mem)
        logger.info(
            "reflection_writer: written=%d parse_failed=%d skipped_no_llm=%d skipped_disabled=%d errors=%d",
            summary.written,
            summary.parse_failed,
            summary.skipped_no_llm,
            summary.skipped_disabled,
            len(summary.errors),
        )
        if summary.errors:
            for e in summary.errors[:5]:
                logger.warning("reflection_writer error: %s", e)
    except Exception as exc:  # pragma: no cover - best-effort
        logger.warning("reflection_writer failed (best-effort): %s", exc)


def ensure_scan_cache(
    trade_date: str | None = None,
    *,
    output_dir: str | None = None,
    compute_signals: bool = True,
    require_news: bool = False,
    refresh_news: bool = False,
    force_news: bool = False,
) -> Path:
    """Ensure the cache needed by scan exists for the requested trade date.

    This is intended for startup-time lazy refresh:
    - if today's scan cache is complete, do nothing
    - if any required market/news cache is missing, refresh once on demand
    """
    td = trade_date or date.today().isoformat()
    cache_dir = Path(output_dir or config.get("results_dir")) / "local_cache"
    gaps = _cache_gaps(cache_dir, td, require_news=require_news)
    if not gaps and not force_news:
        # 缓存齐全: 不跑完整 build。但短线信号是可选通道 (不在 required gap),
        # 缺失时不会触发 build → 这里单独轻量补算 (本地指标计算, 几秒级),
        # 否则 short_term_signals_{td}.json 会像 northbound 一样永远缺失。
        if compute_signals:
            _safe_run_signal_computation(cache_dir, td)
        return cache_dir
    logger.info(
        "Scan cache missing for %s (%s); refreshing on startup.",
        td,
        ", ".join(gaps) if gaps else "force_news",
    )
    return build(
        trade_date=td,
        output_dir=output_dir,
        compute_signals=compute_signals,
        refresh_news=refresh_news,
        force_news=force_news,
    )


def _cache_batch_news(cache_dir: Path, trade_date: str, *, force: bool = False) -> int:
    """Batch pre-cache news for top signal candidates + hot sectors.

    Reads:
      - short_term_signals_{date}.json  → top 20 tickers by composite score
      - hot_sector_constituents_{date}.json → tickers in hot sectors

    Caches ticker-level news + sector-level news so the scanner and
    DataAgent can read from local cache instead of making live API calls.
    """
    td = trade_date
    news_dir = cache_dir / "news" / td
    news_dir.mkdir(parents=True, exist_ok=True)
    sector_news_dir = cache_dir / "sector_news" / td
    sector_news_dir.mkdir(parents=True, exist_ok=True)

    # Collect tickers to cache news for
    target_tickers: list[str] = []
    hot_sector_names: list[str] = []

    # 1. From signal ranking (top 30)
    sig_path = cache_dir / f"short_term_signals_{td}.json"
    if sig_path.exists():
        try:
            sig_data = json.loads(sig_path.read_text("utf-8"))
            ranked = sig_data.get("ranked_tickers", [])
            target_tickers.extend(ranked[:30])
        except Exception as exc:
            logger.debug("Failed to read signal ranking for news batch: %s", exc)

    # 2. From hot sector constituents (pick up to 3 per sector)
    hsc_path = cache_dir / f"hot_sector_constituents_{td}.json"
    if hsc_path.exists():
        try:
            hsc_data = json.loads(hsc_path.read_text("utf-8"))
            hot_sector_names = list(hsc_data.keys())
            for sector_name, tickers in hsc_data.items():
                target_tickers.extend(tickers[:3])  # top 3 per sector
        except Exception as exc:
            logger.debug("Failed to read hot sector constituents: %s", exc)

    # Deduplicate
    seen = set()
    unique_tickers = []
    for t in target_tickers:
        if t not in seen:
            seen.add(t)
            unique_tickers.append(t)
    # 2026-08-08 (拿数据更全): 原截断 12 → 信号 top 30 全保留 + 热点板块 20,
    # 盘后批处理可接受 (单 ticker 新闻 ~5-10s, 增量 ~2-4 min)。
    target_tickers = unique_tickers[:30]
    hot_sector_names = hot_sector_names[:20]

    if not target_tickers and not hot_sector_names:
        logger.debug("No targets for batch news caching")
        _write_news_cache_status(
            news_dir,
            trade_date,
            scope="ticker",
            target_count=0,
            cached_count=0,
            force=force,
        )
        _write_news_cache_status(
            sector_news_dir,
            trade_date,
            scope="sector",
            target_count=0,
            cached_count=0,
            force=force,
        )
        return 0

    logger.info(
        "Batch news caching: %d tickers, %d sectors...",
        len(target_tickers),
        len(hot_sector_names),
    )

    # 3. Cache per-ticker news
    cached_count = 0
    for ticker in target_tickers:
        path = news_dir / f"{ticker.replace('.', '_')}.json"
        if path.exists() and not force:
            cached_count += 1
            continue
        try:
            records = [
                record
                for record in _fetch_news_records(ticker, keyword=None, limit=15)
                if not is_noise_news_record(record)
            ]
            if records:
                atomic_write_text(
                    path, json.dumps(records, ensure_ascii=False, indent=2)
                )
                cached_count += 1
        except Exception as exc:
            logger.debug("News cache failed for %s: %s", ticker, exc)
            continue
        _vendor_jitter(0.1, 0.3)

    # 4. Cache sector news (direct sector keyword first, constituent fallback second)
    sector_cached = 0
    for sector_name in hot_sector_names:
        sec_path = sector_news_dir / f"{_safe_path_part(sector_name, 'sector')}.json"
        if sec_path.exists() and not force:
            sector_cached += 1
            continue

        direct_records = _fetch_sector_news_records(sector_name, limit=15)
        if direct_records:
            atomic_write_text(
                sec_path, json.dumps(direct_records, ensure_ascii=False, indent=2)
            )
            sector_cached += 1
            continue

        # Reuse the sector→ticker mapping from hot_sector_constituents
        try:
            hsc_data = json.loads(
                (cache_dir / f"hot_sector_constituents_{td}.json").read_text("utf-8")
            )
            tickers = hsc_data.get(sector_name, [])[:3]
        except Exception:
            continue
        if not tickers:
            continue

        aggregated: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for ticker in tickers:
            ticker_path = news_dir / f"{ticker.replace('.', '_')}.json"
            if ticker_path.exists() and not force:
                try:
                    records = json.loads(ticker_path.read_text("utf-8"))
                except Exception:
                    records = []
            else:
                records = [
                    record
                    for record in _fetch_news_records(ticker, keyword=None, limit=8)
                    if not is_noise_news_record(record)
                ]
                if records:
                    ticker_path.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write_text(
                        ticker_path, json.dumps(records, ensure_ascii=False, indent=2)
                    )

            for rec in records:
                if is_noise_news_record(rec):
                    continue
                key = rec.get("url", "") or rec.get("title", "")
                if not key or key in seen_urls:
                    continue
                seen_urls.add(key)
                aggregated.append(
                    {
                        **rec,
                        "sector_name": sector_name,
                        "related_ticker": ticker,
                        "news_scope": "sector",
                        "event_type": rec.get("event_type", "板块新闻"),
                        "direct_beneficiaries": [sector_name],
                    }
                )

        if aggregated:
            atomic_write_text(
                sec_path, json.dumps(aggregated, ensure_ascii=False, indent=2)
            )
            sector_cached += 1

    _write_news_cache_status(
        news_dir,
        trade_date,
        scope="ticker",
        target_count=len(target_tickers),
        cached_count=cached_count,
        force=force,
    )
    _write_news_cache_status(
        sector_news_dir,
        trade_date,
        scope="sector",
        target_count=len(hot_sector_names),
        cached_count=sector_cached,
        force=force,
    )

    logger.info(
        "Batch news cached: %d ticker news, %d sector news", cached_count, sector_cached
    )
    return cached_count


def _write_news_cache_status(
    directory: Path,
    trade_date: str,
    *,
    scope: str,
    target_count: int,
    cached_count: int,
    force: bool,
) -> None:
    """Record that startup news caching was attempted for this date/scope."""
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "trade_date": trade_date,
        "scope": scope,
        "target_count": target_count,
        "cached_count": cached_count,
        "force": force,
        "status": "complete",
        "created_at": date.today().isoformat(),
    }
    atomic_write_text(
        directory / "_cache_status.json",
        json.dumps(payload, ensure_ascii=False, indent=2),
    )


def cache_risk_snapshot(
    trade_date: str | None = None,
    *,
    output_dir: str | None = None,
) -> Path:
    """Download and cache one daily risk snapshot using free sources."""
    td = trade_date or date.today().isoformat()
    cache_dir = Path(output_dir or config.get("results_dir")) / "local_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"risk_{td}.json"

    if path.exists():
        return path

    payload = {
        "st_status": _fetch_first_available("get_st_status", trade_date=td),
        "suspended": _fetch_first_available("get_suspended", trade_date=td),
        "delisting": _fetch_first_available("get_delisting", trade_date=td),
    }
    previous = _load_latest_risk_snapshot(cache_dir, exclude_trade_date=td)
    if previous:
        if not payload["st_status"]:
            payload["st_status"] = previous.get("st_status", [])
        if not payload["suspended"]:
            payload["suspended"] = previous.get("suspended", [])
        if not payload["delisting"]:
            payload["delisting"] = previous.get("delisting", [])
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2))
    logger.info(
        "Risk cache saved: %s (st=%d suspended=%d delisting=%d)",
        path,
        len(payload["st_status"]),
        len(payload["suspended"]),
        len(payload["delisting"]),
    )
    return path


def _cache_full_market_etf_daily(
    cache_dir: Path,
    trade_date: str,
    *,
    workers: int = 8,
    days_back: int = 270,
    limit: int | None = None,
) -> int:
    """全市场 ETF 日线 (腾讯 fqkline, 不封 IP) — 候选 ETF 不再缺日线.

    2026-08-10 (e2e 8.10): 512010.SH 等候选 ETF 日线缺失 (旧逻辑只 precache
    top 30), Analysis 报"日线缺失/动量无法验证"。腾讯 web.ifzq.gtimg.cn 实测
    可用且不封 IP; 1571 只 × 并行 ≈ 1 分钟。增量跳过已有。
    """

    import pandas as pd

    spot_path = cache_dir / "etf" / f"etf_spot_{trade_date}.json"
    if not spot_path.exists():
        return 0
    try:
        spot = json.loads(spot_path.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return 0
    codes = [
        str(r.get("code") or "").strip()
        for r in spot
        if isinstance(r, dict) and r.get("code")
    ]
    if limit:
        # 2026-08-10: 按成交额降序取前 limit (build 同步拉 top 300, 覆盖常用候选)
        _amount = lambda r: float(r.get("amount") or 0)  # noqa: E731
        try:
            codes = [
                str(r.get("code") or "").strip()
                for r in sorted(
                    (r for r in spot if isinstance(r, dict) and r.get("code")),
                    key=_amount,
                    reverse=True,
                )[:limit]
            ]
        except Exception:
            codes = codes[:limit]
    if not codes:
        return 0
    daily_dir = cache_dir / "daily"
    daily_dir.mkdir(parents=True, exist_ok=True)
    try:
        start = (date.fromisoformat(trade_date) - timedelta(days=days_back)).isoformat()
    except (TypeError, ValueError):
        start = ""
    from .collector import get_etf_daily_tencent

    def fetch_one(code: str) -> int:
        out_path = daily_dir / f"{code}.parquet"
        if out_path.exists():
            try:
                ex = pd.read_parquet(out_path, columns=["date"])
                if str(ex["date"].astype(str).str[:10].max()) >= trade_date:
                    return 0
            except Exception:
                pass
        try:
            rows = get_etf_daily_tencent(code, start_date=start, end_date=trade_date)
            if not rows:
                return 0
            df = pd.DataFrame(rows)
            date_col = (
                "datetime"
                if "datetime" in df.columns
                else ("trade_date" if "trade_date" in df.columns else "date")
            )
            if date_col not in df.columns:
                return 0
            df["date"] = pd.to_datetime(df[date_col], errors="coerce").dt.strftime(
                "%Y-%m-%d"
            )
            close = pd.to_numeric(df.get("close"), errors="coerce")
            out = pd.DataFrame(
                {
                    "code": code,
                    "date": df["date"],
                    "open": pd.to_numeric(df.get("open"), errors="coerce"),
                    "high": pd.to_numeric(df.get("high"), errors="coerce"),
                    "low": pd.to_numeric(df.get("low"), errors="coerce"),
                    "close": close,
                    "volume": pd.to_numeric(df.get("volume"), errors="coerce"),
                    "amount": pd.to_numeric(df.get("amount"), errors="coerce"),
                    "pctChg": round(close.pct_change() * 100, 2),
                    "data_source": "tencent_fqkline",
                }
            )
            out = out.dropna(subset=["date", "close"])
            out.to_parquet(out_path, index=False)
            return len(out)
        except Exception as exc:  # noqa: BLE001 - 单只失败不阻断
            logger.debug(
                "etf daily full-market failed for %s: %s", code, type(exc).__name__
            )
            return 0

    ok = 0
    total = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for n in ex.map(fetch_one, codes):
            if n:
                ok += 1
                total += n
    logger.info(
        "Full-market ETF daily: %d/%d, %d rows (workers=%d)",
        ok,
        len(codes),
        total,
        workers,
    )
    return ok


def _cache_etf_data(cache_dir: Path, trade_date: str, days_back: int = 270) -> None:
    """预拉 ETF spot 快照 + 活跃 ETF 日线缓存 (best-effort).

    圆桌的 SectorETFSelector 依赖 ETF spot (选池) 与 ETF daily (趋势质量);
    build 前不预拉 → 每次圆桌实时拉 akshare 全市场 spot + ETF 日线, 慢且
    限流。预拉后 local_cache 命中秒读。日线预拉数量 ATA_ETF_PRECACHE_N 可调
    (默认 30, 按成交额降序)。

    2026-08-08: days_back 60 → 270 (≈185 交易日), 覆盖 tier2.factors 的
    6M (≈126 交易日) 动量窗口 (此前 60 天只够 ~3M, 6M 永远缺失)。
    """
    import os as _os

    from .vendor_router import route_to_vendor

    # 1. ETF spot (全市场快照): get_etf_spot_akshare 内部已 save_cached_etf_spot
    spot: list[dict[str, Any]] = []
    try:
        spot = route_to_vendor("get_etf_spot", trade_date=trade_date) or []
    except Exception as exc:
        logger.warning("etf_spot failed (best-effort): %s", exc)
    if not spot:
        logger.warning("ETF spot empty; skip ETF daily precache")
        return

    # 2. 活跃 ETF 日线预拉 (按成交额 top N)
    top_n = int(_os.environ.get("ATA_ETF_PRECACHE_N", "30"))
    ranked = sorted(
        (r for r in spot if isinstance(r, dict) and r.get("code")),
        key=lambda r: _etf_amount(r),
        reverse=True,
    )[:top_n]
    try:
        start = (date.fromisoformat(trade_date) - timedelta(days=days_back)).isoformat()
    except (TypeError, ValueError):
        start = ""
    cached = 0
    for idx, r in enumerate(ranked):
        code = str(r.get("code") or "").strip()
        if not code:
            continue
        try:
            rows = route_to_vendor(
                "get_etf_daily",
                code=code,
                start_date=start,
                end_date=trade_date,
            )
            if isinstance(rows, list) and rows:
                cached += 1
        except Exception as exc:
            logger.debug("ETF daily precache failed for %s: %s", code, exc)
            continue
        if (idx + 1) % 5 == 0:
            logger.info("ETF daily precache: %d/%d", idx + 1, len(ranked))
    logger.info(
        "ETF data: %d spot rows, %d/%d daily precached",
        len(spot),
        cached,
        len(ranked),
    )


def _etf_amount(record: dict[str, Any]) -> float:
    """Spot 记录的成交额 (多种键名兼容), 拉取失败按 0."""
    for key in ("amount", "成交额", "amt"):
        value = record.get(key)
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return 0.0


def _cache_board_index(cache_dir: Path) -> dict[str, list[dict[str, str]]]:
    """Build and save board→stocks reverse index from efinance (concurrent).

    efinance session 是 requests.Session (线程安全 + 连接池), get_belong_board
    可安全并发。89 只 probe 串行 + jitter ≈ 2 分钟 → 并发 8 线程 < 20 秒。
    """
    path = cache_dir / "board_index.json"

    try:
        import efinance as ef
    except ImportError:
        logger.warning("efinance not installed, skipping board index")
        return {}

    codes = list(dict.fromkeys(_BOARD_PROBE_CODES))

    board_index: dict[str, list[dict[str, str]]] = defaultdict(list)
    lock = _threading.Lock()
    done = 0

    def _fetch_one(code: str) -> None:
        nonlocal done
        # 质量保障: 瞬时网络抖动/限流时重试 1 次, 避免丢板块数据
        for attempt in range(2):
            try:
                df = ef.stock.get_belong_board(code)
                if df is None or df.empty:
                    if attempt == 0:
                        _vendor_jitter(0.2, 0.5)
                        continue
                    return
                name = str(df.iloc[0].get("股票名称", "")) if len(df) > 0 else ""
                rows: list[dict[str, str]] = []
                for _, row in df.iterrows():
                    board_name = str(row.get("板块名称", ""))
                    if board_name:
                        rows.append(
                            {
                                "code": code,
                                "name": name,
                                "sector": board_name,
                            }
                        )
                with lock:
                    for item in rows:
                        board_index[item["sector"]].append(item)
                    done += 1
                return
            except Exception:
                if attempt == 0:
                    _vendor_jitter(0.2, 0.5)
                    continue
                return

    # 反爬保护: 分批并发 (每批 8 只), 批间轻量 jitter 0.2-0.5s.
    # 2026-08-03 东财 push2 曾被整段 ban; 全无节流并发有触发限流风险.
    batch_size = _BOARD_WORKERS
    for i in range(0, len(codes), batch_size):
        batch = codes[i : i + batch_size]
        with ThreadPoolExecutor(max_workers=batch_size) as executor:
            list(executor.map(_fetch_one, batch))
        if i + batch_size < len(codes):
            _vendor_jitter(0.2, 0.5)

    # Convert to regular dict for JSON
    result = {k: v for k, v in board_index.items()}
    # 2026-08-10 (build 日志): efinance 拉不到 (东财 DPI/限流) 时 result 空 —
    # 覆盖写会**毁掉已有 485 板块映射** → 板块排名/成分聚合全断。
    # 空结果不覆盖, 保留旧缓存并返回旧内容 (best-effort 构建的自我保护)。
    if not result and path.exists():
        logger.warning(
            "board_index fetch empty (vendor unreachable); keeping existing %s",
            path.name,
        )
        try:
            return json.loads(path.read_text("utf-8"))
        except Exception:  # noqa: BLE001 - 旧文件损坏
            return {}
    atomic_write_text(path, json.dumps(result, ensure_ascii=False, indent=2))
    logger.info(
        "Board index saved: %d boards from %d stocks queried", len(result), done
    )
    return result


def _backfill_sector_ranking_from_daily(
    cache_dir: Path, board_index: dict[str, list[dict[str, str]]], trade_date: str
) -> int:
    """补最近 10 个自然日缺失的 sector_ranking (成分股聚合, 离线).

    2026-08-10 (a-stock-data 调研落地): 历史板块排名此前无法补 (efinance 只
    实时、东财被 DPI 屏蔽) — 全市场 mootdx 日线落地后, 任意历史日可聚合。
    已有 efinance 版 (source 无 constituent_aggregate) 不覆盖; 仅补缺失日。
    """
    filled = 0
    try:
        base = date.fromisoformat(trade_date)
    except ValueError:
        return 0
    for offset in range(1, 11):
        day = (base - timedelta(days=offset)).isoformat()
        path = cache_dir / f"sector_ranking_{day}.json"
        # 已有聚合版 (source=constituent_aggregate) → 跳过; 缺失或旧 efinance 版
        # (口径不统一) → 重算为聚合版 (用户诉求"优先全日线/口径统一")。
        if path.exists():
            try:
                existing = json.loads(path.read_text("utf-8"))
                if (
                    isinstance(existing, list)
                    and existing
                    and existing[0].get("source") == "constituent_aggregate"
                ):
                    continue
            except Exception:
                pass
        rows = _cache_sector_ranking_from_daily(cache_dir, board_index, day)
        if rows:
            filled += 1
    if filled:
        logger.info("Sector ranking backfilled %d historical days (aggregate)", filled)
    return filled


def _cache_sector_ranking_from_daily(
    cache_dir: Path,
    board_index: dict[str, list[dict[str, str]]],
    trade_date: str,
) -> list[dict[str, Any]]:
    """成分股日线聚合算板块排名 (全市场 daily + board_index, 离线可算任意历史日).

    2026-08-10 (a-stock-data 调研落地): efinance 只给实时、东财历史被 DPI 屏蔽,
    但 mootdx 全市场日线已落地 (5700+ 只) → 板块涨幅 = 成分股当日 pctChg 等权均值
    (≥2 只, 避免单票噪声)。写 ``sector_ranking_{date}.json``, 字段对齐 efinance 版。
    """
    import glob as _glob

    import pandas as pd

    rankings: list[dict[str, Any]] = []
    frames = []
    for f in _glob.glob(str(cache_dir / "daily" / "*.parquet")):
        try:
            d = pd.read_parquet(f, columns=["code", "date", "pctChg"])
            frames.append(d)
        except Exception:
            continue
    if not frames:
        logger.debug("sector_ranking_from_daily: no daily parquet for %s", trade_date)
        return rankings
    df = pd.concat(frames, ignore_index=True)
    df["date"] = df["date"].astype(str).str[:10]
    day = df[df["date"] == trade_date]
    if day.empty:
        logger.debug("sector_ranking_from_daily: no %s rows", trade_date)
        return rankings
    pct: dict[str, float] = {}
    for code, v in zip(day["code"].astype(str), day["pctChg"]):
        pct.setdefault(code.split(".")[0], v)
    for sector, members in board_index.items():
        vals = [
            pct[m["code"]]
            for m in members
            if m["code"] in pct and pct[m["code"]] == pct[m["code"]]  # 去 nan
        ]
        if len(vals) >= 2:
            avg = round(sum(vals) / len(vals), 2)
            rankings.append(
                {
                    "sector_name": sector,
                    "change_pct": avg,
                    "strength_score": avg,
                    "rank": 0,
                    "source": "constituent_aggregate",
                }
            )
    rankings.sort(key=lambda r: -r["change_pct"])
    for i, r in enumerate(rankings, start=1):
        r["rank"] = i
    if rankings:
        atomic_write_text(
            cache_dir / f"sector_ranking_{trade_date}.json",
            json.dumps(rankings, ensure_ascii=False, indent=2),
        )
        logger.info(
            "Sector ranking (constituent aggregate): %d sectors for %s",
            len(rankings),
            trade_date,
        )
    return rankings


def _cache_sector_ranking(
    cache_dir: Path,
    board_index: dict[str, list[dict[str, str]]],
    trade_date: str,
) -> list[dict[str, Any]]:
    """Compute and save sector ranking from board index + efinance changes."""
    path = cache_dir / f"sector_ranking_{trade_date}.json"

    try:
        import efinance as ef
    except ImportError:
        logger.warning("efinance not installed, skipping sector ranking")
        return []

    # Get board change % from probe stocks
    probe_codes = list(
        dict.fromkeys(
            c
            for stocks in board_index.values()
            for c in [s["code"] for s in stocks[:1]]
        )
    )[:60]

    board_changes: dict[str, list[float]] = defaultdict(list)
    lock = _threading.Lock()

    def _fetch_one(code: str) -> None:
        # 质量保障: 瞬时失败重试 1 次
        for attempt in range(2):
            try:
                df = ef.stock.get_belong_board(code)
                if df is None or df.empty:
                    if attempt == 0:
                        _vendor_jitter(0.2, 0.5)
                        continue
                    return
                rows: list[tuple[str, float]] = []
                for _, row in df.iterrows():
                    board_name = str(row.get("板块名称", ""))
                    chg = row.get("板块涨幅", None)
                    if board_name and chg is not None:
                        try:
                            rows.append((board_name, float(chg)))
                        except (TypeError, ValueError):
                            pass
                with lock:
                    for board_name, chg in rows:
                        board_changes[board_name].append(chg)
                return
            except Exception:
                if attempt == 0:
                    _vendor_jitter(0.2, 0.5)
                    continue
                return

    # 反爬保护: 分批并发 + 批间轻量 jitter (与 _cache_board_index 一致)
    batch_size = _BOARD_WORKERS
    for i in range(0, len(probe_codes), batch_size):
        batch = probe_codes[i : i + batch_size]
        with ThreadPoolExecutor(max_workers=batch_size) as executor:
            list(executor.map(_fetch_one, batch))
        if i + batch_size < len(probe_codes):
            _vendor_jitter(0.2, 0.5)

    rankings: list[dict[str, Any]] = []
    for name, changes in board_changes.items():
        if len(changes) >= 2:
            avg = sum(changes) / len(changes)
            rankings.append(
                {
                    "sector_name": name,
                    "change_pct": round(avg, 2),
                    "strength_score": round(avg, 2),
                    "data_source": "efinance_cached",
                    "rank": 0,
                }
            )

    rankings.sort(key=lambda x: x["change_pct"], reverse=True)
    for i, r in enumerate(rankings):
        r["rank"] = i + 1

    # 2026-08-14 (build 日志 "Sector ranking: 0 sectors ranked"): 与
    # board_index 同款自我保护 — efinance 抖动/限流拉空时, 无条件覆盖写会把
    # 好的 sector_ranking.json 毁成空数组, 后续读取全部 0。空结果保留旧缓存。
    if not rankings and path.exists():
        logger.warning(
            "sector ranking fetch empty (vendor unreachable); keeping existing %s",
            path.name,
        )
        try:
            return json.loads(path.read_text("utf-8"))
        except Exception:  # noqa: BLE001 - 旧文件损坏
            return []

    atomic_write_text(path, json.dumps(rankings, ensure_ascii=False, indent=2))
    return rankings


def _cache_industry_map(cache_dir: Path) -> dict[str, str]:
    """Best-effort: download stock→industry mapping from baostock."""
    path = cache_dir / "industry_map.json"
    if path.exists():
        return json.loads(path.read_text("utf-8"))

    if _ensure_baostock_session is None:
        logger.warning("baostock collector not available, skipping industry map")
        return {}
    try:
        bs = _ensure_baostock_session()
    except Exception as exc:
        logger.warning("baostock login failed, skipping industry map: %s", exc)
        return {}

    try:
        rs = bs.query_stock_industry()
        if rs.error_code != "0":
            logger.warning("baostock industry query failed: %s", rs.error_msg)
            return {}

        mapping: dict[str, str] = {}
        while rs.next():
            row = dict(zip(rs.fields, rs.get_row_data()))
            code = row.get("code", "")
            industry = row.get("industry", "")
            if code and industry:
                parts = code.split(".")
                if len(parts) == 2:
                    ticker = f"{parts[1]}.{parts[0].upper()}"
                    mapping[ticker] = industry

        atomic_write_text(path, json.dumps(mapping, ensure_ascii=False))
        logger.info(
            "Industry map: %d stocks → %d industries",
            len(mapping),
            len(set(mapping.values())),
        )
        return mapping
    except Exception as exc:
        logger.warning("baostock industry map failed: %s", exc)
        return {}


def _cache_daily_snapshot(
    cache_dir: Path,
    board_index: dict[str, list[dict[str, str]]],
    trade_date: str,
    days_back: int = 60,
) -> int:
    """Download recent daily data via mootdx (TCP, bypasses DPI).

    Falls back to baostock if mootdx is not installed.
    """
    daily_dir = cache_dir / "daily"
    daily_dir.mkdir(parents=True, exist_ok=True)

    # Collect all tickers from board index
    all_tickers: set[str] = set()
    for stocks in board_index.values():
        for s in stocks[:5]:
            all_tickers.add(s["code"])

    # Try to load industry_map for full coverage
    im_path = cache_dir / "industry_map.json"
    if im_path.exists():
        industry_map = json.loads(im_path.read_text("utf-8"))
        all_tickers.update(industry_map.keys())

    # Limit to 500 to control download time
    tickers = sorted(all_tickers)[:500]

    # For a specific historical trade date, Eastmoney kline HTTP is the
    # primary source (concurrent, ~0.3-2s/ticker). baostock (serialized
    # single-socket, 2-6s/ticker) and mootdx remain as fallbacks.
    #
    # 注意: 东财可能部分成功 (反爬/断连)。不能因 cached > 0 就短路 ——
    # 失败 ticker 必须继续降级 baostock/mootdx, 否则当日覆盖会留缺口。
    cached = _cache_via_eastmoney(tickers, daily_dir, trade_date, days_back=days_back)
    logger.info("Daily data (eastmoney): %d stocks cached", cached)

    remaining = [
        t
        for t in tickers
        if not _daily_file_covers(
            daily_dir / f"{t.replace('.', '_')}.parquet", trade_date
        )
    ]
    if remaining:
        cached += _cache_via_baostock(
            remaining, daily_dir, trade_date, days_back=days_back
        )
        logger.info("Daily data (baostock fallback): %d more stocks cached", cached)

    if cached > 0:
        return cached

    try:
        from mootdx.quotes import Quotes

        client = Quotes.factory(market="std")
        cached = _cache_via_mootdx(client, tickers, daily_dir, trade_date)
        if cached > 0:
            logger.info("Daily data (mootdx): %d stocks cached", cached)
            return cached
    except ImportError:
        logger.debug("mootdx not installed")
    return 0


def _cache_via_mootdx(
    client: Any, tickers: list[str], daily_dir: Path, trade_date: str
) -> int:
    """Download daily data via mootdx TCP protocol."""
    cached = 0
    for ticker in tickers:
        cache_path = daily_dir / f"{ticker.replace('.', '_')}.parquet"
        if _daily_file_covers(cache_path, trade_date):
            cached += 1
            continue

        try:
            code = ticker.split(".")[0]
            df = client.bars(symbol=code, frequency=9, offset=60)
            if df is not None and len(df) > 0:
                df["code"] = ticker
                df["data_source"] = "mootdx"
                df.to_parquet(cache_path, index=False)
                DailyStore(daily_dir.parent).merge_and_upsert(
                    ticker, df.to_dict("records")
                )
                if _daily_file_covers(cache_path, trade_date):
                    cached += 1
        except Exception:
            continue
        _vendor_jitter()

    return cached


def _full_market_codes(cache_dir: Path) -> list[str]:
    """全市场 A 股代码列表 (akshare, 缓存 1 天 — 避免每次 22s 拉列表).

    2026-08-10 (a-stock-data 调研落地): 历史板块排名需要成分股日线聚合,
    全市场覆盖是前提 (board_index 只有 89 只, 不够)。列表失败兑底 board_index。
    """
    path = cache_dir / "full_market_codes.json"
    if path.exists():
        try:
            if time.time() - path.stat().st_mtime < 86400:
                codes = json.loads(path.read_text("utf-8"))
                if isinstance(codes, list) and codes:
                    return codes
        except Exception:  # noqa: BLE001 - 列表缓存损坏重新拉
            pass
    try:
        import akshare as ak

        df = ak.stock_info_a_code_name()
        codes = [str(c).zfill(6) for c in df["code"].tolist()]
    except Exception as exc:  # noqa: BLE001 - 列表拉取失败用 board_index 成分
        logger.warning(
            "full-market codes via akshare failed (%s); using board_index", exc
        )
        try:
            bi = json.loads((cache_dir / "board_index.json").read_text("utf-8"))
            codes = sorted({m["code"] for members in bi.values() for m in members})
        except Exception:
            return []
    try:
        path.write_text(json.dumps(codes, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return codes


def _cache_full_market_daily(
    cache_dir: Path,
    trade_date: str,
    *,
    workers: int = 8,
    days_back: int = 60,
    limit: int | None = None,
) -> int:
    """并行 mootdx 拉全市场日线写 ``daily/{code}.parquet`` (通达信 TCP, 不封 IP).

    2026-08-10 (a-stock-data 调研落地): 东财 push2his 被 DPI 屏蔽、baostock 挂,
    全市场历史日线唯一快通道 = mootdx (实测 8 线程 43ms/只 → 5000 只 ≈ 3-4 分钟;
    akshare 新浪源 1.6s/只 慢 37 倍)。增量: 已有 parquet 且含目标日 → 跳过。
    """
    import pandas as pd

    from .collector import _reachable_tdx_server

    codes = _full_market_codes(cache_dir)
    if limit:
        codes = codes[:limit]
    if not codes:
        return 0
    srv = _reachable_tdx_server()
    if srv is None:
        logger.warning("no reachable tdx server; skip full-market daily")
        return 0
    daily_dir = cache_dir / "daily"
    daily_dir.mkdir(parents=True, exist_ok=True)
    try:
        end_dt = pd.Timestamp(trade_date + " 23:59:59")
        start_dt = end_dt - pd.Timedelta(days=days_back + 10)
    except ValueError:
        return 0

    def fetch_one(code: str) -> int:
        out_path = daily_dir / f"{code}.parquet"
        # 增量: 已有且覆盖目标日 → 跳过
        if out_path.exists():
            try:
                ex = pd.read_parquet(out_path, columns=["date"])
                if str(ex["date"].astype(str).str[:10].max()) >= trade_date:
                    return 0
            except Exception:
                pass
        try:
            from ..data_agent.collector import _get_mootdx

            client = _get_mootdx()  # thread-local 池化: 每线程一个连接复用
            # 2026-08-10 (web 日志 0/5539): 通达信服务器瞬时拒连/超时 → 重试 1 次
            df = None
            for _attempt in range(2):
                try:
                    df = client.bars(symbol=code, frequency=9, offset=days_back + 15)
                    if df is not None and not df.empty:
                        break
                except Exception:  # noqa: BLE001 - 瞬时网络错误重试
                    df = None
                time.sleep(0.3 + 0.3 * _attempt)
            if df is None or df.empty:
                return 0
            df = df.copy()
            df["trade_date"] = pd.to_datetime(
                df["datetime"] if "datetime" in df.columns else df["date"],
                errors="coerce",
            )
            df = df[(df["trade_date"] >= start_dt) & (df["trade_date"] <= end_dt)]
            if df.empty:
                return 0
            df = df.sort_values("trade_date")
            close = pd.to_numeric(df["close"], errors="coerce")
            out = pd.DataFrame(
                {
                    "code": code,
                    "date": df["trade_date"].dt.strftime("%Y-%m-%d"),
                    "open": pd.to_numeric(df["open"], errors="coerce"),
                    "high": pd.to_numeric(df["high"], errors="coerce"),
                    "low": pd.to_numeric(df["low"], errors="coerce"),
                    "close": close,
                    "volume": pd.to_numeric(
                        df["volume"] if "volume" in df.columns else df["vol"],
                        errors="coerce",
                    ),
                    "amount": pd.to_numeric(df["amount"], errors="coerce"),
                    # mootdx 无 pctChg → 用 close 涨跌幅近似
                    "pctChg": round(close.pct_change() * 100, 2),
                    "data_source": "mootdx",
                }
            )
            out.to_parquet(out_path, index=False)
            return len(out)
        except Exception as exc:  # noqa: BLE001 - 单票失败不阻断全市场
            logger.debug(
                "full-market daily failed for %s: %s", code, type(exc).__name__
            )
            return -1

    ok = 0
    total = 0
    skipped = 0
    failed = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for n in ex.map(fetch_one, codes):
            if n and n > 0:
                ok += 1
                total += n
            elif n == 0:
                skipped += 1  # 已缓存跳过 (数据已覆盖, 非失败)
            else:
                failed += 1
    # 2026-08-10 (web 日志 0/5539 误导): 区分新增/已缓存/失败 — 数据已全时
    # "0/5539" 是增量跳过, 不是拉取失败。
    logger.info(
        "Full-market daily: %d new, %d already-cached, %d failed (of %d, workers=%d)",
        ok,
        skipped,
        failed,
        len(codes),
        workers,
    )
    return ok


def _cache_via_eastmoney(
    tickers: list[str],
    daily_dir: Path,
    trade_date: str,
    days_back: int = 60,
) -> int:
    """Download daily data via Eastmoney kline HTTP (primary, concurrent).

    HTTP 无单 socket 限制 → 可真正并发 (max_workers=8, 东财单只 ~0.3-2s)。
    baostock 是单 socket 串行 (2-6s/只), 500 只需要 16-50 分钟; 东财并发
    同量级只需要 1-4 分钟。写透缓存由 get_daily_eastmoney 内部完成。
    """
    try:
        import datetime as dt
    except ImportError:  # pragma: no cover - stdlib
        return 0

    from .collector import get_daily_eastmoney

    end_dt = date.fromisoformat(trade_date)
    start_dt = end_dt - dt.timedelta(days=days_back)
    cached = 0

    # Partition tickers into already-cached vs needs-fetch.
    pending: list[str] = []
    for ticker in tickers:
        cache_path = daily_dir / f"{ticker.replace('.', '_')}.parquet"
        if _daily_file_covers(cache_path, trade_date):
            cached += 1
        else:
            pending.append(ticker)

    if not pending:
        return cached

    def _fetch_one(ticker: str) -> bool:
        """Fetch a single ticker via Eastmoney; write-through handled inside."""
        try:
            rows = get_daily_eastmoney(
                ticker,
                start_date=start_dt.isoformat(),
                end_date=end_dt.isoformat(),
            )
            return bool(rows)
        except Exception as exc:
            logger.debug("eastmoney daily fetch failed for %s: %s", ticker, exc)
            return False

    with ThreadPoolExecutor(max_workers=8) as executor:
        for ok in executor.map(_fetch_one, pending):
            if ok:
                cached += 1

    return cached


def _cache_via_baostock(
    tickers: list[str],
    daily_dir: Path,
    trade_date: str,
    days_back: int = 60,
) -> int:
    """Download daily data via baostock (fallback)."""
    try:
        import pandas as pd
        import datetime as dt
    except ImportError:
        return 0

    if _ensure_baostock_session is None:
        logger.warning(
            "baostock collector not available, skipping baostock daily cache"
        )
        return 0

    end_dt = date.fromisoformat(trade_date)
    start_dt = end_dt - dt.timedelta(days=days_back)
    cached = 0

    # Partition tickers into already-cached vs needs-fetch so we don't waste
    # worker slots re-checking the filesystem.
    pending: list[str] = []
    for ticker in tickers:
        cache_path = daily_dir / f"{ticker.replace('.', '_')}.parquet"
        if _daily_file_covers(cache_path, trade_date):
            cached += 1
        else:
            pending.append(ticker)

    if not pending:
        return cached

    def _fetch_one(ticker: str) -> bool:
        """Download a single ticker under the per-call lock.

        BaoStock's session is single-socket, so we serialize the actual
        ``query_history_k_data_plus`` call. File I/O and dataframe work runs
        outside the lock to keep the next request pipelining.
        """
        cache_path = daily_dir / f"{ticker.replace('.', '_')}.parquet"
        try:
            parts = ticker.split(".")
            code = f"{parts[1].lower()}.{parts[0]}"
            with _BAOSTOCK_CALL_LOCK:
                bs = _ensure_baostock_session()
                rs = bs.query_history_k_data_plus(
                    code,
                    "date,code,open,high,low,close,preclose,volume,amount,pctChg,turn",
                    start_date=start_dt.isoformat(),
                    end_date=end_dt.isoformat(),
                    frequency="d",
                    adjustflag="2",
                )
                if rs.error_code != "0":
                    return False
                rows: list[dict[str, Any]] = []
                while rs.next():
                    rows.append(dict(zip(rs.fields, rs.get_row_data())))
            if not rows:
                return False
            df = pd.DataFrame(rows)
            df["data_source"] = "baostock_cached"
            df["code"] = ticker
            df.to_parquet(cache_path, index=False)
            DailyStore(daily_dir.parent).merge_and_upsert(ticker, df.to_dict("records"))
            return True
        except Exception as exc:
            logger.debug("baostock daily fetch failed for %s: %s", ticker, exc)
            return False

    with ThreadPoolExecutor(max_workers=_BAOSTOCK_WORKERS) as executor:
        for ok in executor.map(_fetch_one, pending):
            if ok:
                cached += 1

    return cached


def _daily_file_covers(path: Path, trade_date: str) -> bool:
    """Return True when *path* parquet covers *trade_date* (cached).

    2026-08-14 (web 卡死修复): 原实现 `pd.read_parquet(path)` 全量读入再
    to_datetime — 5799 文件 × 60 天 ≈ 37s/次, health 端点同步调用时冻结
    整个 uvicorn 事件循环。优化:
    - 列投影 (只读日期列, pyarrow 不展开全部列)
    - 进程级 TTL 缓存 (同文件+mtime, 30s 内不重扫)
    """
    if not path.exists():
        return False
    _key = (str(path), getattr(path, "stat", None) and path.stat().st_mtime_ns)
    cached = _DAILY_COVER_CACHE.get(_key)
    if cached is not None:
        return cached
    try:
        import pandas as pd

        # 列投影: 只读日期列, 避免全量 14 列展开 (pyarrow filters columns)
        try:
            df = pd.read_parquet(path, columns=["trade_date"])
        except (KeyError, ValueError):
            df = pd.read_parquet(path, columns=["date"])
        except Exception:
            df = pd.read_parquet(path)
        if df.empty:
            result = False
        else:
            date_col = _daily_date_column(df)
            if date_col is None:
                result = True
            else:
                target = pd.to_datetime(trade_date).date()
                values = pd.to_datetime(df[date_col], errors="coerce").dt.date
                result = bool((values == target).any())
    except Exception:
        result = False
    _DAILY_COVER_CACHE[_key] = result
    if len(_DAILY_COVER_CACHE) > _DAILY_COVER_CACHE_MAX:
        # 简单淘汰: 清一半最旧的 (dict 保插入序)
        for _k in list(_DAILY_COVER_CACHE)[: len(_DAILY_COVER_CACHE) // 2]:
            _DAILY_COVER_CACHE.pop(_k, None)
    return result


def _daily_date_column(df: Any) -> str | None:
    for candidate in ("trade_date", "datetime", "date"):
        if candidate in df.columns:
            return candidate
    return None


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------


def _cache_dragon_tiger(cache_dir: Path, trade_date: str) -> int:
    """Download dragon-tiger board data via efinance."""
    path = cache_dir / f"dragon_tiger_{trade_date}.json"
    if path.exists():
        data = json.loads(path.read_text("utf-8"))
        logger.info("Dragon-tiger: %d records (cached)", len(data))
        return len(data)

    try:
        import efinance as ef
    except ImportError:
        logger.warning("efinance not installed, skipping dragon-tiger")
        return 0

    try:
        df = ef.stock.get_daily_billboard(start_date=trade_date, end_date=trade_date)
        if df is None or df.empty:
            logger.warning("Dragon-tiger: no data for %s", trade_date)
            return 0

        records: list[dict[str, Any]] = []
        for _, row in df.iterrows():
            records.append(
                {
                    "code": str(row.get("股票代码", "")),
                    "name": str(row.get("股票名称", "")),
                    "date": str(row.get("上榜日期", "")),
                    "close": float(row.get("收盘价", 0) or 0),
                    "change_pct": float(row.get("涨跌幅", 0) or 0),
                    "turnover": float(row.get("换手率", 0) or 0),
                    "net_buy": float(row.get("龙虎榜净买额", 0) or 0),
                    "reason": str(row.get("上榜原因", "")),
                }
            )

        atomic_write_text(path, json.dumps(records, ensure_ascii=False))
        logger.info("Dragon-tiger: %d records saved", len(records))
        return len(records)
    except Exception as exc:
        logger.warning("Dragon-tiger failed: %s", exc)
        return 0


def _cache_limit_up(cache_dir: Path, trade_date: str) -> dict[str, Any]:
    """Download limit-up pool via vendor router (akshare)."""
    path = cache_dir / f"limit_up_{trade_date}.json"
    if path.exists():
        data = json.loads(path.read_text("utf-8"))
        logger.info("Limit-up: %d stocks (cached)", len(data.get("stocks", [])))
        return data

    try:
        from .vendor_router import route_to_vendor

        data = route_to_vendor("get_limit_up_tiers", trade_date=trade_date)
        if isinstance(data, dict):
            atomic_write_text(path, json.dumps(data, ensure_ascii=False, default=str))
            logger.info(
                "Limit-up: %d first, %d second, %d third+, %d stocks",
                data.get("first_board", 0),
                data.get("second_board", 0),
                data.get("third_plus", 0),
                len(data.get("stocks", [])),
            )
            return data
    except Exception as exc:
        logger.warning("Limit-up failed: %s", exc)

    fallback = {
        "first_board": 0,
        "second_board": 0,
        "third_plus": 0,
        "stocks": [],
        "data_source": "empty_fallback",
        "note": "limit_up data unavailable during cache build",
    }
    atomic_write_text(path, json.dumps(fallback, ensure_ascii=False, indent=2))
    logger.warning("Limit-up unavailable; wrote empty fallback cache: %s", path)
    return fallback


def _cache_hot_sector_constituents(
    cache_dir: Path, trade_date: str
) -> dict[str, list[str]]:
    """Build hot sector→tickers mapping by querying constituents per sector.

    Public A-share sources are slow and fragile when queried per stock. This
    function therefore uses the hot sector ranking as the driver and fetches
    constituents once per sector, with local board_index as a cheap fallback.
    """
    path = cache_dir / f"hot_sector_constituents_{trade_date}.json"
    if path.exists():
        try:
            data = json.loads(path.read_text("utf-8"))
            logger.info("Hot sector constituents: %d sectors (cached)", len(data))
            return data
        except Exception:
            pass

    ranking_path = cache_dir / f"sector_ranking_{trade_date}.json"
    if not ranking_path.exists():
        logger.warning("No sector ranking for %s", trade_date)
        return {}
    try:
        ranking = json.loads(ranking_path.read_text("utf-8"))
        hot_sector_names = [
            str(s.get("sector_name") or "")
            for s in ranking[:10]
            if s.get("sector_name")
        ]
    except Exception as exc:
        logger.warning("Failed to parse sector ranking: %s", exc)
        return {}

    if not hot_sector_names:
        return {}

    ensure_default_vendor_registration()
    board_index = _read_board_index(cache_dir)
    reverse: dict[str, list[str]] = {}

    for sector_name in hot_sector_names:
        tickers = _fetch_sector_constituent_tickers(sector_name, trade_date)
        if not tickers:
            tickers = _lookup_board_index_tickers(board_index, sector_name)
        if tickers:
            reverse[sector_name] = sorted(set(tickers))
        _vendor_jitter(0.1, 0.3)

    atomic_write_text(path, json.dumps(reverse, ensure_ascii=False, indent=2))
    total = sum(len(v) for v in reverse.values())
    logger.info(
        "Hot sector constituents saved: %d/%d sectors, %d total tickers",
        len(reverse),
        len(hot_sector_names),
        total,
    )
    return reverse


def _fetch_sector_constituent_tickers(sector_name: str, trade_date: str) -> list[str]:
    """Fetch constituent ticker codes for one sector from registered vendors."""
    for vendor in ("akshare", "efinance", "local_cache"):
        impl = get_vendor_impl("get_sector_constituents", vendor)
        if impl is None:
            continue
        try:
            records = impl(sector_name=sector_name, trade_date=trade_date)
        except TypeError:
            try:
                records = impl(sector_name)
            except Exception as exc:
                logger.debug(
                    "constituent fetch failed for %s via %s: %s",
                    sector_name,
                    vendor,
                    exc,
                )
                continue
        except Exception as exc:
            logger.debug(
                "constituent fetch failed for %s via %s: %s", sector_name, vendor, exc
            )
            continue
        tickers = [
            str(record.get("code") or record.get("股票代码") or "")
            for record in records or []
            if isinstance(record, dict)
            and (record.get("code") or record.get("股票代码"))
        ]
        if tickers:
            return tickers
    return []


def _read_board_index(cache_dir: Path) -> dict[str, list[dict[str, Any]]]:
    path = cache_dir / "board_index.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text("utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _lookup_board_index_tickers(
    board_index: dict[str, list[dict[str, Any]]], sector_name: str
) -> list[str]:
    constituents = board_index.get(sector_name, [])
    if not constituents:
        for board_name, records in board_index.items():
            if sector_name in str(board_name) or str(board_name) in sector_name:
                constituents = records
                break
    return [
        str(item.get("code") or item.get("股票代码") or "")
        for item in constituents
        if isinstance(item, dict) and (item.get("code") or item.get("股票代码"))
    ]


def _print_summary(cache_dir: Path) -> None:
    """Print cache summary."""
    files = list(cache_dir.glob("**/*")) if cache_dir.exists() else []
    total_size = sum(f.stat().st_size for f in files if f.is_file())
    print(f"\nCache directory: {cache_dir}")
    print(f"Files: {len(files)}")
    print(f"Total size: {total_size / 1024 / 1024:.1f} MB")
    for f in sorted(files):
        if f.is_file():
            print(f"  {f.relative_to(cache_dir)} ({f.stat().st_size / 1024:.0f} KB)")


def prune_local_cache(
    cache_dir: Path,
    retention_days: int | None = None,
    *,
    now: str | None = None,
) -> dict[str, int]:
    """Delete expired dated cache snapshots (best-effort, never raises).

    保留窗口 (``retention_days`` 自然日, 默认 env ``ATA_CACHE_RETENTION_DAYS``=15,
    约 10 个交易日; 传 ``0`` 禁用)。清理对象:

      - ``news/<date>/`` 与 ``sector_news/<date>/`` 日期目录: 日期早于窗口的删;
        ``YYYYMMDD`` 紧凑目录 (旧版命名遗留, 当前代码无任何读取路径) 一律删。
      - ``northbound_top10_<date>.json`` / ``northbound_<date>.json`` /
        ``risk_<date>.json``: 内嵌日期早于窗口的删。

    安全护栏 (与 ``_nearest_cache_file`` 的 point-in-time 语义对齐):
      - 只删文件名/目录名里能解析出日期的条目; 非日期文件
        (如 ``risk_blacklist.json``) 不动;
      - 未来日期条目不动;
      - daily/etf/financial/board_index/industry_map 等非快照缓存不动。

    Args:
        cache_dir: ``data/results/local_cache`` 目录。
        retention_days: 保留窗口 (自然日); ``None`` 读 env
            ``ATA_CACHE_RETENTION_DAYS`` (默认 15); ``0`` 禁用清理。
        now: 锚定日期 (``YYYY-MM-DD``), 测试用; 默认今天。

    Returns:
        ``{"files": int, "dirs": int}`` 删除统计。
    """
    import os
    import shutil

    from .local_cache import _parse_cache_date

    if retention_days is None:
        try:
            retention_days = int(os.environ.get("ATA_CACHE_RETENTION_DAYS", "15"))
        except ValueError:
            retention_days = 15
    if retention_days <= 0 or not cache_dir.is_dir():
        return {"files": 0, "dirs": 0}

    anchor = _parse_cache_date(now) or date.today()
    cutoff = anchor - timedelta(days=retention_days)

    deleted_files = 0
    deleted_dirs = 0

    def _delete_file(path: Path) -> None:
        nonlocal deleted_files
        try:
            path.unlink()
            deleted_files += 1
            logger.info("prune_local_cache: 删除过期快照 %s", path)
        except OSError as exc:
            logger.warning("prune_local_cache: 删除 %s 失败: %s", path, exc)

    def _delete_dir(path: Path) -> None:
        nonlocal deleted_dirs
        try:
            shutil.rmtree(path)
            deleted_dirs += 1
            logger.info("prune_local_cache: 删除过期快照目录 %s", path)
        except OSError as exc:
            logger.warning("prune_local_cache: 删除目录 %s 失败: %s", path, exc)

    # ── news / sector_news 日期目录 ──
    for root in ("news", "sector_news"):
        base = cache_dir / root
        if not base.is_dir():
            continue
        for sub in base.iterdir():
            if not sub.is_dir():
                continue
            name = sub.name
            # 旧版紧凑 YYYYMMDD 命名遗留目录: 当前无任何读取路径, 一律删
            if len(name) == 8 and name.isdigit():
                _delete_dir(sub)
                continue
            sub_date = _parse_cache_date(name)
            if sub_date is None or sub_date > anchor:
                continue  # 非日期目录 / 未来目录, 不动
            if sub_date < cutoff:
                _delete_dir(sub)

    # ── northbound / risk 每日快照文件 ──
    for pattern in (
        "northbound_top10_*.json",
        "northbound_*.json",
        "risk_*.json",
    ):
        prefix, suffix = pattern.split("*", 1)
        for path in cache_dir.glob(pattern):
            if not path.is_file():
                continue
            name = path.name
            if not name.startswith(prefix) or not name.endswith(suffix):
                continue
            embedded = name[len(prefix) : len(name) - len(suffix)]
            file_date = _parse_cache_date(embedded)
            if file_date is None or file_date > anchor:
                continue  # risk_blacklist.json 等非日期文件 / 未来文件, 不动
            if file_date < cutoff:
                _delete_file(path)

    return {"files": deleted_files, "dirs": deleted_dirs}


def _safe_prune_cache(cache_dir: Path, prune_days: int | None) -> None:
    """Best-effort cache retention; failures must never break the build."""
    try:
        stats = prune_local_cache(cache_dir, retention_days=prune_days)
        if stats["files"] or stats["dirs"]:
            logger.info(
                "prune_local_cache: 删除 %d 个文件 / %d 个目录",
                stats["files"],
                stats["dirs"],
            )
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("cache prune failed (best-effort): %s", exc)


def _is_index_code(code: str) -> bool:
    """True when ``code`` looks like an index rather than a stock.

    指数特征: 沪指/沪基 000xxx/999xxx.SH, 深证指数 399xxx.SZ (深证成指/创业板指等)。
    daily 缓存混入指数时, 成交额 proxy 会误把指数当个股 (e2e 实证:
    000001.SH 上证指数“净买入”1.2 万亿 = 全市场成交额)。
    """
    code = (code or "").strip().upper()
    digits = code.split(".")[0]
    if code.endswith(".SH") and digits.startswith(("000", "999")):
        return True
    if code.endswith(".SZ") and digits.startswith("399"):
        return True
    return False


def _cache_northbound_proxy(cache_dir: Path, trade_date: str) -> None:
    """缓存"资金面 Top20"快照 (文件保持 ``northbound_top10_<date>.json`` 命名兼容)。

    Real northbound flow data is no longer published (2024-08 起沪深港通实时
    数据监管停披, akshare 汇总接口返回全 0)。因此按优先级取真实资金数据:

    1. **龙虎榜资金净买 Top20** (``dragon_tiger_<date>.json``, 真实 net_buy,
       带 name) — ``_source = "dragon_tiger"``
    2. **成交额 Top20 兜底** (旧 proxy 逻辑, 修正: 排除指数代码) —
       ``_source = "turnover_proxy"``, 由注入层标注"非真实北向"

    SQLite 主读 (旧 parquet 全量迁移)。
    """
    path = cache_dir / f"northbound_top10_{trade_date}.json"
    if path.exists():
        logger.debug("Northbound proxy already cached for %s", trade_date)
        return

    # ── 优先: 龙虎榜真实资金净买 (最近可用日期, 含 fallback) ──
    from .local_cache import get_cached_dragon_tiger

    top20: list[dict[str, Any]] = []
    try:
        dt_rows = get_cached_dragon_tiger(trade_date) or []
    except Exception as exc:  # pragma: no cover - 采集增强, 失败走兜底
        logger.debug("dragon_tiger read failed for %s: %s", trade_date, exc)
        dt_rows = []
    dt_valid = [
        r
        for r in dt_rows
        if isinstance(r, dict)
        and r.get("code")
        and not _is_index_code(str(r.get("code")))
    ]
    dt_valid.sort(key=lambda x: float(x.get("net_buy") or 0), reverse=True)
    if dt_valid:
        top20 = [
            {
                "code": str(r.get("code")),
                "name": str(r.get("name") or "").strip(),
                "net_buy": float(r.get("net_buy") or 0),
                "date": str(r.get("date") or trade_date),
                "_source": "dragon_tiger",
            }
            for r in dt_valid[:20]
        ]
        # ADR-0030/0031: 强制 proxy 标记 + sidecar (实际是 dragon_tiger proxy for northbound)
        from .envelope_writer import write_with_envelope

        write_with_envelope(
            path=path,
            records=top20,
            method="get_northbound_top10",
            source="local_cache",
            source_endpoint=f"local://{path}",
            upstream_family="local_cache",
            as_of_date=trade_date,
            is_proxy=True,
            proxy_reason="dragon_tiger_proxy_for_northbound",
        )
        logger.info(
            "Northbound snapshot: %d stocks from dragon_tiger (real net_buy) [ADR-0031 proxy tagged]",
            len(top20),
        )
        return

    # ── 兜底: 成交额 Top20 proxy (修正: 排除指数, 标注 _source) ──
    import pandas as pd

    store = DailyStore(cache_dir)
    store.ensure_all_migrated()
    df = store.read_universe(trade_date, trade_date)
    if df.empty:
        logger.debug("No daily data, skipping northbound proxy")
        return

    target = pd.to_datetime(trade_date).date()
    top_stocks: list[dict[str, Any]] = []
    for ticker, grp in df.groupby("ticker"):
        if _is_index_code(str(ticker)):
            continue
        grp = grp.sort_values("trade_date").reset_index(drop=True)
        target_rows = grp[grp["trade_date"].dt.date == target]
        if target_rows.empty:
            continue
        row = target_rows.iloc[-1]
        amount = None
        if pd.notna(row.get("amount")) and row["amount"] is not None:
            try:
                amount = float(row["amount"])
            except (TypeError, ValueError):
                amount = None
        if (
            amount is None
            and pd.notna(row.get("volume"))
            and pd.notna(row.get("close"))
        ):
            try:
                amount = float(row["volume"]) * float(row["close"])
            except (TypeError, ValueError):
                amount = None
        if amount is None:
            amount = 0
        top_stocks.append(
            {
                "code": str(row.get("ticker") or ticker),
                "name": "",
                "net_buy": amount,  # proxy: turnover amount, 注入层标注非真实净买入
                "_source": "turnover_proxy",
            }
        )

    top_stocks.sort(key=lambda x: x["net_buy"], reverse=True)
    top20 = top_stocks[:20]

    if top20:
        # ADR-0030/0031: 强制 proxy 标记 + sidecar (实际是 turnover proxy for northbound)
        from .envelope_writer import write_with_envelope

        write_with_envelope(
            path=path,
            records=top20,
            method="get_northbound_top10",
            source="local_cache",
            source_endpoint=f"local://{path}",
            upstream_family="local_cache",
            as_of_date=trade_date,
            is_proxy=True,
            proxy_reason="turnover_proxy_for_northbound",
        )
        logger.info(
            "Northbound proxy: %d stocks saved (top turnover, no dragon_tiger) [ADR-0031 proxy tagged]",
            len(top20),
        )
    else:
        logger.debug("No stocks found for northbound proxy")
    return not _cache_gaps(cache_dir, trade_date)


def _load_industry_map(cache_dir: Path, pro: Any):
    """读个股→证监会行业映射 (stock_basic, industry 字段含「证券」等 90+ 行业)。

    文件 ``industry_map.json`` 统一为 ``{ts_code: industry}`` dict (与 baostock
    版 ``_cache_industry_map`` 同格式, 2026-08-08 修复此前 tushare 版写
    ``{"_cached_at", "data"}`` 包装造成的格式冲突)。

    - 文件已存在且为**细分粒度** (industry 含「证券」/「银行」等, 非门类代码) → 复用
    - 文件为 baostock 粗粒度 (全部 ``^[A-Z]\d`` 门类代码, 如 「J67资本市场服务」) →
      用 tushare ``stock_basic`` 拉细分覆盖 (证券估值/涨停板块视图需要细分粒度)
    - 无文件 → tushare 拉全市场, 写同格式

    返回 ``pd.DataFrame(ts_code, industry)``。
    """
    import re as _re
    import pandas as pd

    map_path = cache_dir / "industry_map.json"
    if map_path.exists():
        try:
            raw = json.loads(map_path.read_text(encoding="utf-8"))
        except Exception:
            raw = None
        if isinstance(raw, dict) and raw:
            rows = None
            if "data" in raw and isinstance(raw["data"], list) and raw["data"]:
                rows = raw["data"]
            elif "data" not in raw:
                rows = [{"ts_code": k, "industry": v} for k, v in raw.items()]
            if rows:
                sample = [
                    str(r.get("industry") or "")
                    for r in rows[:60]
                    if isinstance(r, dict)
                ]
                coarse = bool(sample) and all(_re.match(r"^[A-Z]\d", s) for s in sample)
                if not coarse:
                    return pd.DataFrame(rows)[["ts_code", "industry"]]
                logger.info(
                    "industry_map 为 baostock 门类粒度 (%d 行业), 用 tushare 细分覆盖",
                    len(set(sample)),
                )
    sb = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name,industry")
    if sb is None or sb.empty:
        return pd.DataFrame(columns=["ts_code", "industry"])
    keep = sb[["ts_code", "industry"]].dropna()
    try:
        atomic_write_text(
            map_path,
            json.dumps(
                dict(zip(keep["ts_code"], keep["industry"])), ensure_ascii=False
            ),
        )
    except Exception:  # pragma: no cover - 缓存写失败不影响主流程
        pass
    return keep


def _aggregate_sector_valuation(daily_basic, industry_map) -> dict[str, Any]:
    """纯函数: daily_basic × industry_map → 行业估值聚合 (可离线单测).

    ``daily_basic``: ts_code / pe_ttm / pb; ``industry_map``: ts_code / industry。
    每行业输出 pe_ttm_median / pe_ttm_mean / pb_median / sample_count /
    pe_percentile (行业间横截面分位)。
    """
    import pandas as pd

    merged = daily_basic.merge(industry_map, on="ts_code", how="left")
    merged = merged[merged["industry"].notna() & merged["industry"].astype(str).ne("")]
    out: dict[str, Any] = {}
    pe_medians: dict[str, float] = {}
    for industry, grp in merged.groupby("industry"):
        name = str(industry)
        pe = pd.to_numeric(grp["pe_ttm"], errors="coerce").dropna()
        pb = pd.to_numeric(grp["pb"], errors="coerce").dropna()
        rec: dict[str, Any] = {"sample_count": int(len(grp))}
        if not pe.empty:
            rec["pe_ttm_median"] = float(pe.median())
            rec["pe_ttm_mean"] = float(pe.mean())
            pe_medians[name] = float(pe.median())
        if not pb.empty:
            rec["pb_median"] = float(pb.median())
        out[name] = rec
    if pe_medians:
        ordered = sorted(pe_medians.values())
        for industry, m in pe_medians.items():
            out[industry]["pe_percentile"] = round(
                ordered.index(m) / max(len(ordered) - 1, 1), 4
            )
    return out


def _cache_sector_valuation(cache_dir: Path, trade_date: str) -> None:
    """板块估值缓存 (2026-08-12: 东财免费不限额为第一源, tushare 兜底).

    之前依赖 tushare daily_basic (免费 5 次/天, 超限后板块估值长期缺失)。
    东财板块行情接口 (push2delay) 直接返回板块 PE (f9), 免费无 key 不限量,
    一次请求全市场板块 — 作为第一数据源。tushare 保留兜底 (配额充足时
    提供样本数 / PB 中位数等更细字段)。
    """
    path = cache_dir / f"sector_valuation_{trade_date}.json"
    if path.exists():
        logger.debug("Sector valuation already cached for %s", trade_date)
        return
    # 2026-08-10 (用户反馈): 东财 push2 被 DPI 屏蔽 + tushare 无权限 → 样本 0。
    # 腾讯盘口批量 PE/PB 实测可用 (不封 IP) → 第一源。
    _cache_sector_valuation_tencent(cache_dir, trade_date)
    if path.exists():
        return
    # 1) 东财 (免费不限额, 第一源 — 被 DPI 屏蔽时腾讯已先行)
    _cache_sector_valuation_eastmoney(cache_dir, trade_date)
    if path.exists():
        return
    # 2) tushare 兜底 (配额充足时)
    _cache_sector_valuation_tushare(cache_dir, trade_date)


def _cache_sector_valuation_tencent(cache_dir: Path, trade_date: str) -> None:
    """腾讯盘口 PE/PB 批量估值 (不封 IP, 替代被 DPI 屏蔽的东财 push2 板块估值).

    2026-08-10 (e2e 观测 + 用户反馈): 东财 push2 被 DPI 屏蔽 + tushare 无权限
    → sector_valuation 样本 0, 估值分位无统计基础。腾讯 qt.gtimg.cn 实测可
    用且支持批量 (q=sh600519,sz300750,...), PE(TTM)=字段39, PB=字段46。
    全市场 5539 只 × 80/请求 ≈ 70 请求 (~25s)。按 industry_map 聚合行业
    PE/PB 中位数 + 行业间横截面分位。
    """
    import statistics as _stat

    import requests as _req

    path = cache_dir / f"sector_valuation_{trade_date}.json"
    if path.exists():
        # 2026-08-10 (e2e 8.10): 已有文件但所有行业 sample_count=0 (东财凌晨
        # 拉空的垃圾版, 样本 0 分位无统计基础) → 用腾讯真实样本版覆盖。
        try:
            existing = json.loads(path.read_text("utf-8"))
            _has_sample = any(
                isinstance(r, dict) and r.get("sample_count") for r in existing.values()
            )
            if _has_sample:
                return
        except Exception:  # noqa: BLE001 - 文件损坏重写
            pass
    codes = _full_market_codes(cache_dir)
    if not codes:
        return
    pe_pb: dict[str, tuple[float, float]] = {}
    for i in range(0, len(codes), 80):
        batch = codes[i : i + 80]
        q = ",".join(
            ("sh" if c.startswith(("60", "68", "51", "50")) else "sz") + c
            for c in batch
        )
        try:
            r = _req.get(
                f"https://qt.gtimg.cn/q={q}",
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=8,
            )
            r.encoding = "gbk"
            for line in r.text.strip().split(";"):
                if "=" not in line or "~" not in line:
                    continue
                parts = line.split("~")
                if len(parts) <= 46:
                    continue
                code = str(parts[2]).strip()
                try:
                    pe = float(parts[39])
                    pb = float(parts[46])
                except (IndexError, ValueError):
                    continue
                if pe > 0 and pb > 0:
                    pe_pb[code] = (pe, pb)
        except Exception as exc:  # noqa: BLE001 - 单批失败跳过
            logger.debug("sector valuation tencent batch failed: %s", exc)
            continue
    if not pe_pb:
        logger.debug("sector valuation tencent: no PE/PB fetched for %s", trade_date)
        return
    try:
        industry_map = json.loads((cache_dir / "industry_map.json").read_text("utf-8"))
    except Exception:  # noqa: BLE001
        industry_map = {}
    # 按行业聚合: PE/PB 中位数 + 行业间分位
    by_industry: dict[str, tuple[list[float], list[float]]] = {}
    for ts_code, industry in (industry_map or {}).items():
        code6 = str(ts_code).split(".")[0]
        if code6 in pe_pb:
            by_industry.setdefault(str(industry), ([], []))
            by_industry[str(industry)][0].append(pe_pb[code6][0])
            by_industry[str(industry)][1].append(pe_pb[code6][1])
    out: dict[str, Any] = {}
    pe_medians: dict[str, float] = {}
    for industry, (pes, pbs) in by_industry.items():
        if len(pes) < 2:
            continue
        pe_med = round(_stat.median(pes), 2)
        pb_med = round(_stat.median(pbs), 2)
        pe_medians[industry] = pe_med
        out[industry] = {
            "pe_ttm_median": pe_med,
            "pb_median": pb_med,
            "sample_count": len(pes),
            "source": "tencent_qt",
        }
    # 行业间 PE/PB 分位 (0-1, 对齐 _build_valuation_note 的 :.0% 渲染)
    ranked = sorted(pe_medians.values())
    pb_ranked = sorted(e["pb_median"] for e in out.values())
    for industry, entry in out.items():
        pe_med = entry["pe_ttm_median"]
        below = sum(1 for v in ranked if v < pe_med)
        entry["pe_percentile"] = round(below / len(ranked), 4) if ranked else None
        pb_med = entry["pb_median"]
        below_pb = sum(1 for v in pb_ranked if v < pb_med)
        entry["pb_percentile"] = (
            round(below_pb / len(pb_ranked), 4) if pb_ranked else None
        )
    if out:
        # 2026-08-10 (对齐): get_cached_sector_valuation 期望**平铺**格式
        # {industry: rec, _meta: {...}} — 此前写成嵌套 industries 读不到
        # (又是"能写读不到"类 bug)。
        out_flat = {
            **out,
            "_meta": {"trade_date": trade_date, "data_source": "tencent_qt"},
        }
        atomic_write_text(
            path,
            json.dumps(out_flat, ensure_ascii=False, indent=2),
        )
        logger.info(
            "Sector valuation (tencent): %d industries for %s", len(out), trade_date
        )


def _cache_sector_valuation_tushare(cache_dir: Path, trade_date: str) -> None:
    """Tushare 全市场板块估值缓存 (兜底源).

    1. ``daily_basic(trade_date)`` — 全市场个股 PE(TTM)/PB
    2. ``stock_basic`` — 个股 → 证监会行业
    3. 按行业聚合: PE/PB 中位数 + 行业间横截面分位

    无 ``TUSHARE_API_TOKEN`` / 接口失败 → 不写缓存 (东财源已先试过)。
    """
    path = cache_dir / f"sector_valuation_{trade_date}.json"
    token = config.get("tushare_token", "")
    if not token:
        return
    try:
        import tushare as ts
        import pandas as pd
        from datetime import datetime

        pro = ts.pro_api(token)
        db = pro.daily_basic(
            trade_date=trade_date.replace("-", ""), fields="ts_code,pe_ttm,pb"
        )
        if db is None or db.empty:
            logger.debug("daily_basic empty for %s", trade_date)
            return
        industry_map = _load_industry_map(cache_dir, pro)
        if industry_map.empty:
            logger.debug("industry map empty, skipping sector valuation")
            return
    except Exception as exc:  # pragma: no cover - 采集增强, 失败不阻断 build
        logger.debug("sector valuation tushare failed: %s", exc)
        return

    merged = db.merge(industry_map, on="ts_code", how="left")
    merged = merged[merged["industry"].notna() & merged["industry"].astype(str).ne("")]
    merged = db.merge(industry_map, on="ts_code", how="left")
    merged = merged[merged["industry"].notna() & merged["industry"].astype(str).ne("")]
    out: dict[str, Any] = {}
    pe_medians: dict[str, float] = {}
    for industry, grp in merged.groupby("industry"):
        name = str(industry)
        pe = pd.to_numeric(grp["pe_ttm"], errors="coerce").dropna()
        pb = pd.to_numeric(grp["pb"], errors="coerce").dropna()
        rec: dict[str, Any] = {"sample_count": int(len(grp))}
        if not pe.empty:
            rec["pe_ttm_median"] = float(pe.median())
            rec["pe_ttm_mean"] = float(pe.mean())
            pe_medians[name] = float(pe.median())
        if not pb.empty:
            rec["pb_median"] = float(pb.median())
        out[name] = rec

    if pe_medians:
        ordered = sorted(pe_medians.values())
        for industry, m in pe_medians.items():
            out[industry]["pe_percentile"] = round(
                ordered.index(m) / max(len(ordered) - 1, 1), 4
            )

    out["_meta"] = {
        "trade_date": trade_date,
        "data_source": "tushare_daily_basic",
        "sector_count": sum(1 for k in out if k != "_meta"),
        "cached_at": datetime.now().isoformat(timespec="seconds"),
    }
    atomic_write_text(path, json.dumps(out, ensure_ascii=False, indent=2))
    logger.info(
        "Sector valuation saved: %d sectors (%s)",
        out["_meta"]["sector_count"],
        trade_date,
    )


def _cache_sector_valuation_eastmoney(cache_dir: Path, trade_date: str) -> None:
    """板块估值缓存 — 东财 push2delay (免费不限额, tushare 配额兜底).

    东财板块行情接口直接拿板块 PE (f9), 一次请求全市场板块。输出格式兼容
    tushare 版。PE 为负 (亏损板块) 不参与分位。
    """
    from datetime import datetime

    path = cache_dir / f"sector_valuation_{trade_date}.json"
    if path.exists():
        return
    try:
        from .collector import get_valuation_eastmoney

        rows = get_valuation_eastmoney(top_n=100)
    except Exception as exc:  # pragma: no cover - 采集增强, 失败不阻断 build
        logger.warning("sector valuation eastmoney failed (best-effort): %s", exc)
        return
    if not rows:
        return
    out: dict[str, Any] = {}
    for r in rows:
        sector = str(r.get("sector") or "").strip()
        pe = r.get("pe")
        if not sector:
            continue
        rec: dict[str, Any] = {
            "sample_count": 0,
            "pe_ttm_median": pe,
            "pe_percentile": None,
            "data_source": "eastmoney_push2",
        }
        if r.get("pb") is not None:
            rec["pb_median"] = r["pb"]
        if r.get("net_inflow_main") is not None:
            rec["net_inflow_main"] = r["net_inflow_main"]
        out[sector] = rec
    pes = sorted(
        rec["pe_ttm_median"]
        for rec in out.values()
        if isinstance(rec.get("pe_ttm_median"), (int, float))
        and rec["pe_ttm_median"] > 0
    )
    if pes:
        for sector, rec in out.items():
            pe = rec.get("pe_ttm_median")
            if isinstance(pe, (int, float)) and pe > 0:
                rec["pe_percentile"] = round(pes.index(pe) / max(len(pes) - 1, 1), 4)
    out["_meta"] = {
        "trade_date": trade_date,
        "data_source": "eastmoney_push2",
        "sector_count": sum(1 for k in out if k != "_meta"),
        "cached_at": datetime.now().isoformat(timespec="seconds"),
        "note": "东财板块行情 PE (免费不限额); tushare 配额超限时兜底",
    }
    atomic_write_text(path, json.dumps(out, ensure_ascii=False, indent=2))
    logger.info(
        "Sector valuation (eastmoney) saved: %d sectors (%s)",
        out["_meta"]["sector_count"],
        trade_date,
    )


def _cache_moneyflow(cache_dir: Path, trade_date: str) -> None:
    """板块级主力净流入缓存 (东财 push2delay/push2, 免费无 key).

    2026-08-12: 支撑"资金流入但板块没涨"背离筛选 — get_moneyflow 在线可用,
    但历史交易日需要落盘。输出 ``moneyflow_<trade_date>.json``。

    注: 东财接口只给最近交易日实时数据; 补历史日期时写入的是最近交易日
    的板块资金流 (数据源限制, 注入层按 trade_date 标注)。
    """
    from datetime import datetime

    path = cache_dir / f"moneyflow_{trade_date}.json"
    if path.exists():
        logger.debug("Moneyflow already cached for %s", trade_date)
        return
    try:
        from .collector import get_moneyflow_eastmoney

        rows = get_moneyflow_eastmoney(top_n=50)
        if not rows:
            logger.debug("moneyflow empty for %s", trade_date)
            return
        payload = {
            "trade_date": trade_date,
            "data_source": "eastmoney_push2",
            "items": rows,
            "cached_at": datetime.now().isoformat(timespec="seconds"),
        }
        atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2))
        logger.info("Moneyflow cached: %d sectors (%s)", len(rows), trade_date)
    except Exception as exc:  # pragma: no cover - 采集增强, 失败不阻断 build
        logger.warning("moneyflow cache failed (best-effort): %s", exc)


def _cache_gaps(
    cache_dir: Path, trade_date: str, *, require_news: bool = False
) -> list[str]:
    required = [
        ("board_index", cache_dir / "board_index.json"),
        ("sector_ranking", cache_dir / f"sector_ranking_{trade_date}.json"),
        ("dragon_tiger", cache_dir / f"dragon_tiger_{trade_date}.json"),
        ("limit_up", cache_dir / f"limit_up_{trade_date}.json"),
        ("risk_snapshot", cache_dir / f"risk_{trade_date}.json"),
        # 2026-08-08: northbound proxy 缺失也要触发 build, 否则当日北向永远
        # 回退前 5 天 (生成依赖当日日线, 在 build 流程第 7.5 步执行)。
        ("northbound_top10", cache_dir / f"northbound_top10_{trade_date}.json"),
        # 2026-08-12: 板块级主力净流入 (背离筛选数据源)。
        ("moneyflow", cache_dir / f"moneyflow_{trade_date}.json"),
    ]
    daily_dir = cache_dir / "daily"
    gaps = [name for name, path in required if not path.exists()]
    if not _daily_cache_covers_trade_date(daily_dir, trade_date):
        gaps.append("daily_parquet")
    if require_news:
        news_dir = cache_dir / "news" / trade_date
        sector_news_dir = cache_dir / "sector_news" / trade_date
        if not _news_cache_scope_ready(news_dir):
            gaps.append("news")
        if not _news_cache_scope_ready(sector_news_dir):
            gaps.append("sector_news")
    return gaps


def _cache_ready(cache_dir: Path, trade_date: str) -> bool:
    """Return True when required market cache files exist for a trade date."""
    return not _cache_gaps(cache_dir, trade_date)


DAILY_COVERAGE_MIN = 30
"""Minimum daily parquet files that must cover a trade date to count as ready.

扫描池规模约 30 只: 只有 ≥30 只都覆盖该日, 才能确认当日日 K 已批量补齐。
2026-08-08 实测: 603 个 daily parquet 仅 29 个覆盖 2026-08-07 时, 旧逻辑
"至少一个覆盖" 仍判 ready → build 跳过补齐 (Local cache hit) → 扫描时逐票
实时抓 baostock 2-6s/只, 单次扫描 11.8s。
"""


def _daily_cache_covers_trade_date(daily_dir: Path, trade_date: str) -> bool:
    """Return True when >= DAILY_COVERAGE_MIN parquet files cover trade_date.

    早期版本只要求"至少一个 parquet 覆盖该日"即判 build ready, 单文件命中就
    假 ready → build 跳过 daily 补齐 → 扫描池几乎全 miss 后逐票在线抓取。
    现在用 _daily_file_covers 逐个统计覆盖该日的 parquet 数量, 达到阈值即
    短路返回 True; 阈值取扫描池规模 (DAILY_COVERAGE_MIN), 只有批量补齐到位
    才允许跳过 build。
    """
    if not daily_dir.exists():
        return False
    covered = 0
    for path in daily_dir.glob("*.parquet"):
        if _daily_file_covers(path, trade_date):
            covered += 1
            if covered >= DAILY_COVERAGE_MIN:
                return True
    return False


def _news_cache_scope_ready(directory: Path) -> bool:
    """Return True when a news cache scope exists or has an attempt marker."""
    if not directory.exists():
        return False
    return any(directory.glob("*.json"))


def _print_cache_gaps(cache_dir: Path, trade_date: str) -> None:
    gaps = _cache_gaps(cache_dir, trade_date)
    optional_news = _cache_gaps(cache_dir, trade_date, require_news=True)
    optional_only = [gap for gap in optional_news if gap not in gaps]
    if gaps:
        print(f"\nCache gaps for {trade_date}: {', '.join(gaps)}")
    else:
        print(f"\nCache gaps for {trade_date}: none")
    if optional_only:
        print(f"Optional cache gaps: {', '.join(optional_only)}")


def _load_latest_risk_snapshot(
    cache_dir: Path, *, exclude_trade_date: str
) -> dict[str, Any] | None:
    snapshots = sorted(cache_dir.glob("risk_*.json"), reverse=True)
    for path in snapshots:
        if path.stem == f"risk_{exclude_trade_date}":
            continue
        try:
            payload = json.loads(path.read_text("utf-8"))
        except Exception:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _safe_path_part(value: str, fallback: str) -> str:
    safe = _SAFE_PATH_PART.sub("_", value).strip("._")
    return safe or fallback


def _fetch_news_records(
    ticker: str,
    *,
    keyword: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Fetch news from multiple sources and aggregate, deduplicating by URL."""
    ensure_default_vendor_registration()
    merged: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def _add(records: list[dict[str, Any]]) -> int:
        added = 0
        for r in records:
            url = str(r.get("url", "") or r.get("title", ""))
            if url and url in seen_urls:
                continue
            if url:
                seen_urls.add(url)
            merged.append(r)
            added += 1
            if len(merged) >= limit:
                break
        return added

    attempts = [
        ("eastmoney", {"code": ticker, "limit": limit}),
    ]
    # Supplement with global news filtered by keyword
    stock_keyword = keyword or _default_news_keyword(ticker) or ticker.split(".")[0]
    attempts.append(("eastmoney_global", {"keyword": stock_keyword, "limit": limit}))

    for vendor, kwargs in attempts:
        impl = get_vendor_impl("get_news", vendor)
        if impl is None:
            continue
        try:
            data = impl(**kwargs)
            if isinstance(data, list):
                _add(data)
        except Exception as exc:
            logger.debug("news fetch failed for %s via %s: %s", ticker, vendor, exc)
            continue
        if len(merged) >= limit:
            return merged[:limit]

    # Sina as fallback if still under limit
    try:
        sina_impl = get_vendor_impl("get_news", "sina")
        if sina_impl is not None:
            sina_data = sina_impl(
                code=ticker, keyword=keyword, limit=limit - len(merged)
            )
            if isinstance(sina_data, list):
                _add(sina_data)
    except Exception:
        pass

    return merged[:limit] if merged else []


def _fetch_sector_news_records(
    sector_name: str,
    *,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Fetch sector-level news directly by sector keyword before stock proxies."""
    ensure_default_vendor_registration()
    query = str(sector_name or "").strip()
    if not query:
        return []

    merged: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def _add(records: list[dict[str, Any]]) -> None:
        for record in records:
            if not isinstance(record, dict) or is_noise_news_record(record):
                continue
            key = str(record.get("url") or record.get("title") or "")
            if not key or key in seen_urls:
                continue
            seen_urls.add(key)
            merged.append(
                {
                    **record,
                    "sector_name": record.get("sector_name") or query,
                    "news_scope": record.get("news_scope") or "sector",
                    "event_type": record.get("event_type", "板块新闻"),
                    "direct_beneficiaries": record.get("direct_beneficiaries")
                    or [query],
                    "sector_match_mode": record.get("sector_match_mode")
                    or "direct_keyword",
                }
            )
            if len(merged) >= limit:
                break

    for vendor in ("eastmoney_global", "cls"):
        if len(merged) >= limit:
            break
        impl = get_vendor_impl("get_news", vendor)
        if impl is None:
            continue
        try:
            data = impl(sector=query, keyword=query, limit=limit - len(merged))
            if isinstance(data, list):
                _add(data)
        except Exception as exc:
            logger.debug(
                "sector news fetch failed for %s via %s: %s", query, vendor, exc
            )
            continue

    return merged[:limit]


def _default_news_keyword(ticker: str) -> str | None:
    try:
        from .stock_profile import StockProfileResolver

        profile = StockProfileResolver().resolve(ticker)
        return profile.company_name or None
    except Exception:
        return None


def _fetch_first_available(method: str, **kwargs: Any) -> list[Any]:
    ensure_default_vendor_registration()
    vendor_order = {
        "get_st_status": ["local_cache", "baostock"],
        "get_suspended": ["local_cache", "baostock"],
        "get_delisting": ["local_cache", "baostock"],
    }.get(method, [])
    for vendor in vendor_order:
        impl = get_vendor_impl(method, vendor)
        if impl is None:
            continue
        try:
            data = impl(**kwargs)
            if isinstance(data, list) and data:
                return data
        except Exception as exc:
            logger.warning(
                "risk cache fetch failed for %s via %s: %s", method, vendor, exc
            )
            continue
    return []


# ------------------------------------------------------------------
# Short-term signal computation (batch from cache)
# ------------------------------------------------------------------


def _safe_run_signal_computation(cache_dir: Path, trade_date: str) -> None:
    """Run short-term signal computation; never raise (build is best-effort)."""
    try:
        _run_signal_computation(cache_dir, trade_date)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("short_term_signals failed (best-effort): %s", exc)


def _run_signal_computation(cache_dir: Path, trade_date: str) -> None:
    """Compute short-term signals from cached data and save results."""
    try:
        from .short_term_signals import compute_short_term_signals

        logger.info("=== Computing short-term signals for %s ===", trade_date)
        results = compute_short_term_signals(
            trade_date=trade_date,
            cache_dir=cache_dir,
            save=True,
        )
        if results:
            bullish = sum(1 for r in results.values() if r.composite >= 55)
            bearish = sum(1 for r in results.values() if r.composite <= 45)
            logger.info(
                "Signals computed: %d tickers (%d bullish, %d bearish, %d neutral)",
                len(results),
                bullish,
                bearish,
                len(results) - bullish - bearish,
            )
        else:
            logger.warning("No signals computed (cache data may be insufficient)")
    except ImportError:
        logger.warning(
            "short_term_signals module not available, skipping signal computation"
        )
    except Exception as exc:
        logger.warning("Signal computation failed: %s", exc)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
    )

    parser = argparse.ArgumentParser(
        description="Build local data cache for offline use"
    )
    parser.add_argument("--date", "-d", help="Trade date (default: today)")
    parser.add_argument("--output-dir", "-o", help="Output directory")
    parser.add_argument(
        "--days-back",
        type=int,
        default=60,
        help="Days of daily data to cache (default: 60, for signal computation)",
    )
    parser.add_argument(
        "--compute-signals",
        action="store_true",
        default=True,
        help="Compute short-term signals after caching (default: True)",
    )
    parser.add_argument(
        "--no-signals",
        action="store_false",
        dest="compute_signals",
        help="Skip signal computation",
    )
    parser.add_argument(
        "--no-news",
        action="store_false",
        dest="refresh_news",
        help="Skip daily news pre-cache refresh",
    )
    parser.add_argument(
        "--force-news",
        action="store_true",
        help="Re-fetch today's cached news files even if they already exist",
    )
    parser.add_argument(
        "--prune-days",
        type=int,
        default=None,
        help="缓存保留窗口（自然日；默认 env ATA_CACHE_RETENTION_DAYS=15；0=禁用清理）",
    )
    args = parser.parse_args()

    build(
        trade_date=args.date,
        output_dir=args.output_dir,
        days_back=args.days_back,
        compute_signals=args.compute_signals,
        refresh_news=args.refresh_news,
        force_news=args.force_news,
        prune_days=args.prune_days,
    )


if __name__ == "__main__":
    main()
