"""Local data cache built from baostock — no eastmoney dependency.

Downloads and caches daily OHLCV data + industry classifications from
baostock, then computes sector rankings locally. When eastmoney push2
endpoints are blocked, the scanner falls back to this cache.
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from ..config import config
from ..core.atomic_write import atomic_write_text
from .cache_manifest import CacheManifest
from .daily_store import DailyStore
from .news_text import is_noise_news_record

logger = logging.getLogger(__name__)

_CACHE_DIR = Path(config.get("results_dir")) / "local_cache"
_SAFE_PATH_PART = re.compile(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]+")


def _workspace_cache_dir() -> Path:
    return Path(config.get("project_dir", ".")) / "local_cache"


@dataclass
class LocalCache:
    """Local data cache independent of eastmoney push2 endpoints."""

    days_back: int = 30
    cache_dir: Path = field(default_factory=lambda: _CACHE_DIR)

    def __post_init__(self) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            self.cache_dir = _workspace_cache_dir()
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def ensure_sector_data(self, trade_date: str | None = None) -> dict[str, Any]:
        """Ensure sector ranking + constituents cache exists and is fresh.

        Returns a dict with:
          - sectors: list of {sector_name, change_pct, strength_score}
          - constituents: {sector_name: [{code, name}, ...]}
        """
        td = trade_date or date.today().isoformat()
        cache_path = self.cache_dir / f"sector_cache_{td}.json"

        if cache_path.exists():
            logger.info("Sector cache hit for %s", td)
            return json.loads(cache_path.read_text("utf-8"))

        logger.info("Building sector cache for %s from baostock...", td)
        data = self._build_sector_cache(td)
        atomic_write_text(cache_path, json.dumps(data, ensure_ascii=False, indent=2))
        return data

    def ensure_daily_data(
        self,
        ticker: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[dict[str, Any]]:
        """Get daily OHLCV data, incrementally repairing local cache gaps.

        SQLite (``daily.db``) 是主存储: 先读 SQLite, 无该 ticker 且旧 parquet
        存在则惰性迁移; 抓取后 ``merge_and_upsert`` 原子写 SQLite, 并保留
        parquet 双写 (Phase A) 以维持 manifest/checksum/readiness 一致。
        """
        end = _normalize_date(end_date or date.today().isoformat())
        start = _normalize_date(
            start_date
            or (date.fromisoformat(end) - timedelta(days=self.days_back)).isoformat()
        )
        cache_path = self.cache_dir / "daily" / f"{ticker.replace('.', '_')}.parquet"
        manifest = CacheManifest(self.cache_dir)
        store = DailyStore(self.cache_dir)

        # 惰性迁移: SQLite 无该 ticker 且旧 parquet 在 → 迁入
        store.ensure_migrated(ticker)

        existing = store.read_range(ticker)
        if self._covers_range(existing, start, end):
            # 纯缓存命中是读路径: 不重写 manifest (避免读路径的写放大 +
            # 并发 os.replace 竞争; manifest 只反映数据落地状态)。
            return self._records_with_cache_status(
                self._filter_daily_frame(existing, start, end),
                "cache_hit",
            )

        try:
            fetched = _canonicalize_daily_df(
                self._fetch_daily_primary(ticker, start, end)
            )
        except Exception as exc:
            logger.warning("Daily cache repair failed for %s: %s", ticker, exc)
            if not existing.empty:
                self._update_daily_manifest(
                    manifest,
                    ticker,
                    cache_path,
                    existing,
                    status="stale_cache_used",
                    notes=[str(exc)],
                )
            # 2026-08-08 (宁缺毋滥): 当日数据拿不到时不再静默降级返回旧缓存。
            # 旧缓存只覆盖请求区间一部分 (完整覆盖已走上方 cache_hit), 返回
            # 部分旧数据会让上层误以为当日数据可用 → 分析基于过时行情。
            return []

        if fetched.empty:
            if not existing.empty:
                self._update_daily_manifest(
                    manifest,
                    ticker,
                    cache_path,
                    existing,
                    status="cache_partial",
                    notes=["vendor_fetch_returned_empty"],
                )
            return []

        if self._scale_changed(existing, fetched):
            # qfq 除权后整体重标度: 旧缓存 scale 过时, 全量重建到当前 scale,
            # 否则增量合并跨边界会静默算错收益率.
            earliest = self._earliest_daily_date(existing)
            if earliest is not None:
                logger.warning(
                    "qfq scale change detected for %s; rebuilding cache from %s",
                    ticker,
                    earliest.date().isoformat(),
                )
                try:
                    fetched = _canonicalize_daily_df(
                        self._fetch_daily_primary(
                            ticker, earliest.date().isoformat(), end
                        )
                    )
                except Exception as exc:
                    logger.warning("Cache rebuild failed for %s: %s", ticker, exc)

        merged = self._merge_daily_frames(existing, fetched)

        # 写 SQLite (并发安全 upsert) + parquet 双写 (Phase A)
        store.merge_and_upsert(ticker, merged.to_dict("records"))
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        merged.to_parquet(cache_path, index=False)
        self._update_daily_manifest(
            manifest, ticker, cache_path, merged, status="vendor_fetch"
        )
        return self._records_with_cache_status(
            self._filter_daily_frame(merged, start, end),
            "vendor_fetch",
        )

    def _read_daily_cache(self, cache_path: Path) -> pd.DataFrame:
        df = pd.read_parquet(cache_path)
        date_col = _daily_date_column(df)
        if date_col:
            df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
        return _coerce_numeric_columns(df)

    def _fetch_daily_eastmoney(
        self, ticker: str, start_date: str, end_date: str
    ) -> pd.DataFrame:
        """Fetch daily OHLCV via Eastmoney kline HTTP (在线修复主源).

        Args:
            ticker: A 股 ticker, 如 ``000001.SZ``。
            start_date: 含起始日 (``YYYY-MM-DD``)。
            end_date: 含结束日 (``YYYY-MM-DD``)。

        Returns:
            canonical 日线 DataFrame (trade_date/open/close/...),
            ``data_source="eastmoney"``; 供应商返回空时返回空 DataFrame。

        Raises:
            NoMarketDataError: 东财拉取失败, 由调用方 (``_fetch_daily_primary``)
                降级到 baostock。
        """
        from .collector import get_daily_eastmoney

        records = get_daily_eastmoney(ticker, start_date=start_date, end_date=end_date)
        if not records:
            return pd.DataFrame()
        return _coerce_numeric_columns(pd.DataFrame(records))

    def _fetch_daily_primary(
        self, ticker: str, start_date: str, end_date: str
    ) -> pd.DataFrame:
        """在线修复主源: 优先 mootdx (通达信, 不封 IP), 失败降级 baostock.

        2026-08-10 (用户反馈: 仍先撞东财 DPI 屏蔽刷屏): 原实现硬编码
        eastmoney 优先 — 本机 push2his 被 DPI 屏蔽, 每 ticker 撞 8s timeout。
        改走 vendor 链 (local_cache → mootdx → baostock → eastmoney),
        mootdx 通达信实测 43ms/只。东财只作最后兜底。
        """
        from .vendor_router import route_to_vendor

        try:
            rows = route_to_vendor(
                "get_daily",
                code=ticker,
                start_date=start_date,
                end_date=end_date,
                # 2026-08-10 (递归修复): False 阻止 local_cache vendor 再触发
                # 在线修复 (_fetch_daily_primary → route → local_cache miss →
                # _fetch_daily_primary → 无限递归 maximum recursion depth)。
                allow_online_repair=False,
            )
            if rows:
                return _coerce_numeric_columns(pd.DataFrame(rows))
        except Exception as exc:
            logger.warning(
                "daily primary failed for %s: %s",
                ticker,
                exc,
            )
            return self._fetch_daily_baostock(ticker, start_date, end_date)

    def _fetch_daily_baostock(
        self, ticker: str, start_date: str, end_date: str
    ) -> pd.DataFrame:
        from .collector import _ensure_baostock_session, _serialized_baostock

        bs = _ensure_baostock_session()
        with _serialized_baostock():
            rs = bs.query_history_k_data_plus(
                self._to_baostock_code(ticker),
                "date,code,open,high,low,close,preclose,volume,amount,pctChg,turn",
                start_date=start_date,
                end_date=end_date,
                frequency="d",
                adjustflag="2",
            )
            rows: list[dict[str, Any]] = []
            while getattr(rs, "error_code", "0") == "0" and rs.next():
                row = dict(zip(rs.fields, rs.get_row_data()))
                row["data_source"] = "baostock"
                row["code"] = ticker
                rows.append(row)
        return _coerce_numeric_columns(pd.DataFrame(rows))

    def _merge_daily_frames(
        self, existing: pd.DataFrame, fetched: pd.DataFrame
    ) -> pd.DataFrame:
        frames = [df for df in (existing, fetched) if df is not None and not df.empty]
        if not frames:
            return pd.DataFrame()
        merged = pd.concat(frames, ignore_index=True, sort=False)
        date_col = _daily_date_column(merged)
        if date_col:
            merged[date_col] = pd.to_datetime(merged[date_col], errors="coerce")
            dedupe_cols = [date_col]
            # code 仅在两侧都有真实值时参与去重; 否则 (如 SQLite existing 无
            # code 列 + baostock fetched 有 code) 按 code+trade_date 去重会
            # 把同一天当成两行, 产生重复。
            if "code" in merged.columns and not merged["code"].isna().any():
                dedupe_cols.insert(0, "code")
            merged = merged.dropna(subset=[date_col]).drop_duplicates(
                subset=dedupe_cols, keep="last"
            )
            merged = merged.sort_values(date_col)
        return merged

    @staticmethod
    def _earliest_daily_date(existing: pd.DataFrame) -> pd.Timestamp | None:
        if existing is None or existing.empty:
            return None
        date_col = _daily_date_column(existing)
        if not date_col:
            return None
        return existing[date_col].min()

    @staticmethod
    def _scale_changed(existing: pd.DataFrame, fetched: pd.DataFrame) -> bool:
        """前复权 (qfq) 序列在除权后整体重标度.

        增量合并旧 scale 与新 scale 的切片会在边界产生静默算错的收益率.
        判定: 重叠日期 close 相对偏差 > 0.5%, 或无重叠时边界跳变 > 20%
        (正常日波动一般到不了; 误报最多触发一次重建, 不会产生错数据).
        """
        if existing is None or existing.empty or fetched is None or fetched.empty:
            return False
        date_col = _daily_date_column(existing)
        if (
            not date_col
            or "close" not in existing.columns
            or "close" not in fetched.columns
        ):
            return False

        def _as_date_str(df: pd.DataFrame) -> pd.DataFrame:
            col = _daily_date_column(df)
            if not col:
                return df
            return df.assign(
                **{
                    col: pd.to_datetime(df[col], errors="coerce").dt.strftime(
                        "%Y-%m-%d"
                    )
                }
            )

        existing = _as_date_str(existing)
        fetched = _as_date_str(fetched)
        key_cols = ["code", date_col] if "code" in existing.columns else [date_col]
        overlap = existing.merge(fetched, on=key_cols, suffixes=("_old", "_new"))
        if not overlap.empty:
            denom = overlap["close_old"].abs().replace(0, pd.NA)
            rel = (overlap["close_new"] - overlap["close_old"]).abs() / denom
            if bool((rel > 0.005).any()):
                return True
        old_last = existing.sort_values(date_col).iloc[-1]
        new_first = fetched.sort_values(date_col).iloc[0]
        old_close = old_last.get("close")
        new_close = new_first.get("close")
        if old_close and new_close and float(old_close) > 0:
            gap = abs(float(new_close) - float(old_close)) / float(old_close)
            if gap > 0.20:
                return True
        return False

    def _filter_daily_frame(
        self, df: pd.DataFrame, start_date: str, end_date: str
    ) -> pd.DataFrame:
        if df.empty:
            return df
        frame = df.copy()
        date_col = _daily_date_column(frame)
        if not date_col:
            return frame
        frame[date_col] = pd.to_datetime(frame[date_col], errors="coerce")
        dates = frame[date_col].dt.date
        start = pd.to_datetime(start_date).date()
        end = pd.to_datetime(end_date).date()
        return frame[(dates >= start) & (dates <= end)]

    def _covers_range(self, df: pd.DataFrame, start_date: str, end_date: str) -> bool:
        bounds = self._daily_bounds(df)
        if not bounds:
            return False
        observed_start, observed_end = bounds
        return (
            observed_start <= pd.to_datetime(start_date).date()
            and observed_end >= pd.to_datetime(end_date).date()
        )

    def _daily_bounds(self, df: pd.DataFrame) -> tuple[date, date] | None:
        if df.empty:
            return None
        date_col = _daily_date_column(df)
        if not date_col:
            return None
        dates = pd.to_datetime(df[date_col], errors="coerce").dropna().dt.date
        if dates.empty:
            return None
        return dates.min(), dates.max()

    def _update_daily_manifest(
        self,
        manifest: CacheManifest,
        ticker: str,
        cache_path: Path,
        df: pd.DataFrame,
        *,
        status: str,
        notes: list[str] | None = None,
    ) -> None:
        bounds = self._daily_bounds(df)
        source = self._source_from_frame(df)
        manifest.update_daily(
            ticker=ticker,
            path=cache_path,
            start_date=str(bounds[0]) if bounds else None,
            end_date=str(bounds[1]) if bounds else None,
            source=source,
            row_count=int(len(df)),
            status=status,
            notes=notes,
        )

    @staticmethod
    def _source_from_frame(df: pd.DataFrame) -> str:
        if "data_source" not in df.columns:
            return "local_cache"
        sources = sorted(
            {str(value) for value in df["data_source"].dropna().unique() if str(value)}
        )
        return ",".join(sources) if sources else "local_cache"

    @staticmethod
    def _records_with_cache_status(
        df: pd.DataFrame, status: str
    ) -> list[dict[str, Any]]:
        if df.empty:
            return []
        # 数据访问契约 (DailyBarRecord.trade_date: str) 要求字符串日期; SQLite/parquet
        # 读出的 datetime64 经 to_dict 会泄漏成 pandas Timestamp → schema_fail, 本地
        # 缓存被契约拒绝后只能退到实时供应商 (供应商限流/宕机时即"缓存未命中")。
        # 统一把 datetime 列转成 ISO 字符串日期, 与 SQLite 落盘的 TEXT 格式一致。
        df = df.copy()
        for col in df.columns:
            if pd.api.types.is_datetime64_any_dtype(df[col]):
                df[col] = df[col].dt.strftime("%Y-%m-%d")
        records = df.to_dict("records")
        for record in records:
            record.setdefault("data_source", "local_cache")
            record["_cache_status"] = status
        return records

    # ------------------------------------------------------------------
    # Builders
    # ------------------------------------------------------------------

    def _fetch_industry_map(self) -> dict[str, str]:
        """Query baostock for stock→industry mapping."""
        from .collector import _ensure_baostock_session

        bs = _ensure_baostock_session()
        rs = bs.query_stock_industry()
        mapping: dict[str, str] = {}
        while rs.next():
            row = dict(zip(rs.fields, rs.get_row_data()))
            code = row.get("code", "")
            industry = row.get("industry", "")
            if code and industry:
                # Normalize: sz.000001 → 000001.SZ
                parts = code.split(".")
                if len(parts) == 2:
                    suffix = parts[0].upper()
                    digits = parts[1]
                    ticker = f"{digits}.{suffix}"
                    mapping[ticker] = industry
        return mapping

    def _build_sector_cache(self, trade_date: str) -> dict[str, Any]:
        """Compute sector rankings from recent daily data.

        1. Download daily data for representative stocks from each industry
        2. Aggregate by industry to compute avg change %
        3. Rank industries by performance
        """
        # Load industry map
        industry_map = self._load_industry_map()
        if not industry_map:
            try:
                industry_map = self._fetch_industry_map()
            except Exception as exc:
                logger.warning("baostock industry fetch failed: %s", exc)
                industry_map = {}

        if not industry_map:
            return {
                "sectors": [],
                "constituents": {},
                "source": "baostock",
                "note": "no industry data available",
            }

        # Get representative stocks per industry (first 10 per industry)
        ind_stocks: dict[str, list[str]] = defaultdict(list)
        for ticker, ind in industry_map.items():
            if len(ind_stocks[ind]) < 10:
                ind_stocks[ind].append(ticker)

        # Download recent daily data for these stocks
        end_dt = date.fromisoformat(trade_date)
        start_dt = end_dt - timedelta(days=self.days_back)

        from .collector import _ensure_baostock_session, _serialized_baostock

        bs = _ensure_baostock_session()
        ind_performance: dict[str, list[float]] = defaultdict(list)

        for ind, tickers in ind_stocks.items():
            for ticker in tickers[:5]:  # First 5 stocks per industry
                try:
                    code = self._to_baostock_code(ticker)
                    with _serialized_baostock():
                        rs = bs.query_history_k_data_plus(
                            code,
                            "date,pctChg",
                            start_date=start_dt.isoformat(),
                            end_date=end_dt.isoformat(),
                            frequency="d",
                            adjustflag="2",
                        )
                        while rs.next():
                            row = dict(zip(rs.fields, rs.get_row_data()))
                            pct = float(row.get("pctChg", 0) or 0)
                            ind_performance[ind].append(pct)
                except Exception:
                    continue

        # Rank by average performance (all industries collected above)
        rankings: list[dict[str, Any]] = []
        for ind, changes in ind_performance.items():
            if not changes:
                continue
            avg_pct = sum(changes) / len(changes)
            rankings.append(
                {
                    "sector_name": ind,
                    "change_pct": round(avg_pct, 2),
                    "strength_score": round(avg_pct, 2),
                    "data_source": "baostock_computed",
                }
            )

        rankings.sort(key=lambda x: x["change_pct"], reverse=True)

        # Build constituents
        constituents: dict[str, list[dict[str, str]]] = {}
        for ind, tickers in ind_stocks.items():
            constituents[ind] = [
                {"code": t, "name": "", "sector": ind} for t in tickers[:30]
            ]

        return {
            "sectors": rankings,
            "constituents": constituents,
            "source": "baostock_computed",
            "trade_date": trade_date,
        }

    def _cache_daily_batch(self, trade_date: str, industry_map: dict[str, str]) -> int:
        """Cache daily data for top stocks to local parquet."""
        from concurrent.futures import ThreadPoolExecutor
        from .collector import _ensure_baostock_session
        import threading as _threading

        daily_dir = self.cache_dir / "daily"
        daily_dir.mkdir(parents=True, exist_ok=True)

        end_dt = date.fromisoformat(trade_date)
        start_dt = end_dt - timedelta(days=self.days_back)
        cached = 0
        call_lock = _threading.Lock()

        # Pre-partition to skip already-cached tickers before paying thread overhead.
        pending: list[str] = []
        for ticker in list(industry_map.keys())[:500]:
            cache_path = daily_dir / f"{ticker.replace('.', '_')}.parquet"
            if cache_path.exists():
                cached += 1
            else:
                pending.append(ticker)

        if not pending:
            return cached

        def _fetch_one(ticker: str) -> bool:
            cache_path = daily_dir / f"{ticker.replace('.', '_')}.parquet"
            try:
                from .collector import _serialized_baostock

                code = self._to_baostock_code(ticker)
                with call_lock:
                    bs = _ensure_baostock_session()
                    with _serialized_baostock():  # 进程级串行, 防与探针等并发交错
                        rs = bs.query_history_k_data_plus(
                            code,
                            "date,code,open,high,low,close,preclose,volume,amount,pctChg,turn",
                            start_date=start_dt.isoformat(),
                            end_date=end_dt.isoformat(),
                            frequency="d",
                            adjustflag="2",
                        )
                        rows: list[dict[str, Any]] = []
                        while rs.next():
                            rows.append(dict(zip(rs.fields, rs.get_row_data())))
                if not rows:
                    return False
                df = pd.DataFrame(rows)
                df["data_source"] = "baostock"
                df["code"] = ticker
                df.to_parquet(cache_path, index=False)
                DailyStore(self.cache_dir).merge_and_upsert(
                    ticker, df.to_dict("records")
                )
                return True
            except Exception:
                return False

        with ThreadPoolExecutor(max_workers=4) as executor:
            for ok in executor.map(_fetch_one, pending):
                if ok:
                    cached += 1

        return cached

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _load_industry_map(self) -> dict[str, str]:
        """Load cached industry map if it exists."""
        path = self.cache_dir / "industry_map.json"
        if path.exists():
            return json.loads(path.read_text("utf-8"))
        return {}

    @staticmethod
    def _to_baostock_code(ticker: str) -> str:
        """Convert 000001.SZ → sz.000001."""
        parts = ticker.split(".")
        if len(parts) == 2:
            return f"{parts[1].lower()}.{parts[0]}"
        return ticker


def get_cached_sector_data(
    trade_date: str | None = None, top_n: int = 10
) -> list[dict[str, Any]]:
    """Convenience: get sector ranking from local cache.

    Reads from sector_ranking_{date}.json created by build_cache.py.
    Falls back to the baostock-computed sector_cache_{date}.json if the
    efinance ranking cache is missing OR empty. When even the sector
    cache only has constituents (no ranking fields), derive a coarse
    ranking by sorting sectors by constituent count.
    """
    td = trade_date or date.today().isoformat()
    cache = LocalCache()

    # Prefer efinance-based ranking cache (from build_cache.py)
    ranking_path = cache.cache_dir / f"sector_ranking_{td}.json"
    if ranking_path.exists():
        try:
            data = json.loads(ranking_path.read_text("utf-8") or "[]")
        except (OSError, ValueError):
            data = []
        if data:
            return data[:top_n]
        # Ranking file exists but is empty (e.g. efinance 装好但拿不到数据) — fall through

    # Fall back to baostock-computed cache
    data = cache.ensure_sector_data(td)
    sectors = data.get("sectors", [])
    if not sectors:
        # sector_cache may only contain `constituents` (no ranking fields).
        # Derive a coarse ranking by sector size so callers still get a
        # non-empty list whenever constituents are available.
        constituents = data.get("constituents", {}) or {}
        if constituents:
            ordered = sorted(
                constituents.items(),
                key=lambda kv: len(kv[1]),
                reverse=True,
            )
            sectors = [
                {
                    "sector_name": name,
                    "change_pct": 0.0,
                    "strength_score": float(len(members)),
                    "data_source": "constituents_derived",
                    "rank": i + 1,
                }
                for i, (name, members) in enumerate(ordered)
            ]
    return sectors[:top_n]


def get_cached_sector_constituents(
    sector_name: str,
    trade_date: str | None = None,
) -> list[dict[str, Any]]:
    """Convenience: get constituents for a sector from local cache.

    Reads from board_index.json created by build_cache.py.
    """
    cache = LocalCache()

    # Prefer efinance-based board index (from build_cache.py)
    idx_path = cache.cache_dir / "board_index.json"
    if idx_path.exists():
        board_index = json.loads(idx_path.read_text("utf-8"))
        constituents = board_index.get(sector_name, [])
        if constituents:
            return constituents
        # Fuzzy match
        for bname, stocks in board_index.items():
            if sector_name in bname or bname in sector_name:
                return stocks

    # Fall back to baostock-computed cache
    data = cache.ensure_sector_data(trade_date)
    constituents = data.get("constituents", {})
    return constituents.get(sector_name, [])


def get_cached_daily(
    ticker: str,
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    allow_online_repair: bool = True,
) -> list[dict[str, Any]]:
    """Convenience: get daily data from local cache (SQLite-primary).

    Uses ``LocalCache.ensure_daily_data`` so callers get incremental cache
    repair and manifest updates. ``allow_online_repair=False`` 走 SQLite 直读
    (旧 parquet 惰性迁移兜底), 不改签名 → 8 个调用方零改动。
    """
    cache = LocalCache()
    if allow_online_repair:
        return cache.ensure_daily_data(ticker, start_date, end_date)

    store = DailyStore(cache.cache_dir)
    store.ensure_migrated(ticker)
    existing = store.read_range(
        ticker,
        _normalize_date(start_date) if start_date else None,
        _normalize_date(end_date) if end_date else None,
    )
    if not existing.empty:
        return cache._records_with_cache_status(existing, "cache_only")

    cache_path = cache.cache_dir / "daily" / f"{ticker.replace('.', '_')}.parquet"
    if not cache_path.exists():
        return []
    try:
        frame = cache._read_daily_cache(cache_path)
        if start_date and end_date:
            frame = cache._filter_daily_frame(
                frame,
                _normalize_date(start_date),
                _normalize_date(end_date),
            )
        return cache._records_with_cache_status(frame, "cache_only")
    except Exception as exc:
        logger.warning("Failed to read daily cache for %s: %s", ticker, exc)
        return []


def _parse_cache_date(value: str) -> date | None:
    """Parse an ISO (``YYYY-MM-DD``) or compact (``YYYYMMDD``) cache date."""
    raw = str(value or "").strip()
    if len(raw) == 8 and raw.isdigit():
        raw = f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _nearest_cache_file(pattern: str, trade_date: str | None = None) -> Path | None:
    """Find cached file matching *pattern* for *trade_date*, falling back to the
    most recent dated file that is *not newer than* *trade_date*.

    Point-in-time guarantee: a missing file for a historical date must never
    fall back to a *future* file (that would leak tomorrow's limit-up pool /
    dragon-tiger / risk list into a backtest). Non-date files that happen to
    match the glob (e.g. ``risk_blacklist.json`` matching ``risk_*.json``) are
    also excluded.
    """
    td = trade_date or date.today().isoformat()
    cache = LocalCache()
    exact = cache.cache_dir / pattern.replace("*", td)
    if exact.exists():
        return exact

    td_date = _parse_cache_date(td)
    prefix, suffix = pattern.split("*", 1)
    matches: list[tuple[str, Path]] = []
    for path in cache.cache_dir.glob(pattern):
        name = path.name
        if not name.startswith(prefix) or not name.endswith(suffix):
            continue
        embedded = name[len(prefix) : len(name) - len(suffix)]
        file_date = _parse_cache_date(embedded)
        if file_date is None:
            continue  # not a dated cache file (e.g. risk_blacklist.json)
        if td_date is not None and file_date > td_date:
            continue  # future file would leak data forward in time
        matches.append((name, path))
    if matches:
        matches.sort(key=lambda item: item[0], reverse=True)
        best = matches[0][1]
        logger.debug("Cache miss for %s, falling back to %s", exact.name, best.name)
        return best
    return None


def get_cached_market_breadth(trade_date: str | None = None) -> dict[str, Any]:
    """Compute a market-breadth proxy from cached daily data (SQLite-primary).

    2026-08-13: 优先读落盘缓存 ``market_breadth_{td}.json`` (首次实时算完
    write-through 落盘), 之后直接读, 避免每天重复扫描全市场日线。
    """
    td = trade_date or date.today().isoformat()
    cache = LocalCache()
    cached_path = cache.cache_dir / f"market_breadth_{td}.json"
    if cached_path.exists():
        try:
            return json.loads(cached_path.read_text("utf-8"))
        except Exception as exc:  # pragma: no cover - 缓存损坏重算
            logger.debug("market breadth cache read failed: %s", exc)
    store = DailyStore(cache.cache_dir)
    store.ensure_all_migrated()
    target = pd.to_datetime(td).date()
    # 只读最近窗口 (目标日 + 前 ~20 天, 覆盖 pre_close/前收兜底)
    window_start = (target - timedelta(days=20)).isoformat()
    df = store.read_universe(window_start, td)
    if df.empty:
        return {}

    advance_count = 0
    decline_count = 0
    flat_count = 0
    sample_size = 0
    matched_rows = 0

    for _, grp in df.groupby("ticker"):
        grp = grp.sort_values("trade_date").reset_index(drop=True)
        target_rows = grp[grp["trade_date"].dt.date == target]
        if target_rows.empty:
            continue
        idx = int(target_rows.index[-1])
        row = grp.iloc[idx]
        pct = None
        if pd.notna(row.get("pct_chg")) and row["pct_chg"] is not None:
            try:
                pct = float(row["pct_chg"])
            except (TypeError, ValueError):
                pct = None
        if (
            pct is None
            and pd.notna(row.get("pre_close"))
            and pd.notna(row.get("close"))
        ):
            try:
                pre = float(row["pre_close"])
                if pre:
                    pct = (float(row["close"]) / pre - 1.0) * 100
            except (TypeError, ValueError):
                pct = None
        if pct is None and idx > 0 and pd.notna(row.get("close")):
            prev = grp.iloc[idx - 1]
            if pd.notna(prev.get("close")):
                try:
                    prev_close = float(prev["close"])
                    if prev_close:
                        pct = (float(row["close"]) / prev_close - 1.0) * 100
                except (TypeError, ValueError):
                    pct = None
        if pct is None:
            continue
        matched_rows += 1
        if pct > 0:
            advance_count += 1
        elif pct < 0:
            decline_count += 1
        else:
            flat_count += 1
        sample_size += 1

    if sample_size == 0:
        return {}
    result = {
        "trade_date": td,
        "advance_count": advance_count,
        "decline_count": decline_count,
        "flat_count": flat_count,
        "sample_size": sample_size,
        "coverage_note": "proxy_from_cached_daily_universe",
        "matched_rows": matched_rows,
    }
    # 2026-08-13: write-through 落盘 — 首次算完存 market_breadth_{td}.json,
    # 之后直接读缓存, 避免每天重复扫描全市场日线算涨跌家数。
    try:
        save_cached_market_breadth(result, td)
    except Exception as exc:  # pragma: no cover - 落盘失败不影响返回
        logger.debug("market breadth cache write failed: %s", exc)
    return result


def save_cached_market_breadth(data: dict[str, Any], trade_date: str | None = None) -> str:
    """落盘涨跌家数 (market_breadth_{trade_date}.json)."""
    td = trade_date or date.today().isoformat()
    cache = LocalCache()
    path = cache.cache_dir / f"market_breadth_{td}.json"
    atomic_write_text(
        path, json.dumps(data, ensure_ascii=False, indent=2, default=str)
    )
    return str(path)


def get_cached_dragon_tiger(trade_date: str | None = None) -> list[dict[str, Any]]:
    """Read cached dragon-tiger data, falling back to most recent available date."""
    path = _nearest_cache_file("dragon_tiger_*.json", trade_date)
    if path and path.exists():
        return json.loads(path.read_text("utf-8"))
    return []


def get_cached_limit_up(trade_date: str | None = None) -> dict[str, Any]:
    """Read cached limit-up pool data, falling back to most recent available date."""
    path = _nearest_cache_file("limit_up_*.json", trade_date)
    if path and path.exists():
        return json.loads(path.read_text("utf-8"))
    return {}


def _coerce_cached_news_record(record: dict[str, Any]) -> dict[str, Any]:
    """契约 (NewsRecord 字符串字段) 拒绝 None; 旧缓存记录可能把 code 等写成 None,
    读侧归一成空串, 否则 get_news/local_cache 被契约 schema_fail 后缓存被跳过。"""
    for fld in ("code", "source", "time", "url", "type", "summary"):
        if record.get(fld) is None:
            record[fld] = ""
    return record


def get_cached_news(ticker: str, trade_date: str | None = None) -> list[dict[str, Any]]:
    """Read cached ticker news from local storage."""
    td = trade_date or date.today().isoformat()
    cache = LocalCache()
    path = cache.cache_dir / "news" / td / f"{ticker.replace('.', '_')}.json"
    if path.exists():
        data = json.loads(path.read_text("utf-8"))
        if isinstance(data, list):
            return [
                _coerce_cached_news_record(record)
                for record in data
                if isinstance(record, dict) and not is_noise_news_record(record)
            ]
    return []


def get_ticker_recent_news(
    ticker: str,
    trade_date: str | None = None,
    max_days_back: int = 7,
    max_items: int = 5,
) -> list[dict[str, Any]]:
    """Find the most recent cached news for *ticker* across the last
    *max_days_back* trade days.

    Used as a last-resort fallback when a scan finds zero news for the
    requested date and the sector_news bucket is also empty.  Walks
    ``news/<trade_date>`` directories from newest to oldest, returning
    the first non-empty file it finds.

    Returns:
        list of news records (most recent first), up to ``max_items``.
    """
    cache = LocalCache()
    news_root = cache.cache_dir / "news"
    if not news_root.is_dir():
        return []
    candidates: list[Path] = []
    if trade_date and (news_root / trade_date).is_dir():
        candidates.append(news_root / trade_date)
    # walk dates newest-first; never go beyond the requested trade_date,
    # otherwise replay/backtest leaks future-dated news (look-ahead)
    for sub in sorted(
        (p for p in news_root.iterdir() if p.is_dir()),
        key=lambda p: p.name,
        reverse=True,
    ):
        if trade_date and sub.name > trade_date:
            continue
        if sub in candidates:
            continue
        candidates.append(sub)
        if len(candidates) >= max_days_back:
            break
    safe = ticker.replace(".", "_")
    for d in candidates:
        fp = d / f"{safe}.json"
        if not fp.exists():
            continue
        try:
            data = json.loads(fp.read_text("utf-8"))
        except Exception:
            continue
        if not isinstance(data, list):
            continue
        items = [r for r in data if isinstance(r, dict) and not is_noise_news_record(r)]
        if items:
            return items[:max_items]
    return []


def save_cached_daily(ticker: str, records: list[dict[str, Any]]) -> str:
    """Merge online daily records into the local parquet cache."""
    cache = LocalCache()
    cache_path = cache.cache_dir / "daily" / f"{ticker.replace('.', '_')}.parquet"
    fetched = pd.DataFrame(records)
    if fetched.empty:
        return str(cache_path)
    fetched["code"] = ticker

    existing = pd.DataFrame()
    if cache_path.exists():
        try:
            existing = cache._read_daily_cache(cache_path)
        except Exception as exc:
            logger.warning(
                "Failed to read existing daily cache for %s: %s", ticker, exc
            )

    merged = cache._merge_daily_frames(existing, fetched)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    merged.to_parquet(cache_path, index=False)
    DailyStore(cache.cache_dir).merge_and_upsert(ticker, merged.to_dict("records"))
    cache._update_daily_manifest(
        CacheManifest(cache.cache_dir),
        ticker,
        cache_path,
        merged,
        status="write_through",
    )
    return str(cache_path)


def save_cached_news(
    ticker: str,
    records: list[dict[str, Any]],
    trade_date: str | None = None,
) -> str:
    """Merge online ticker news into the local date-partitioned cache."""
    td = trade_date or date.today().isoformat()
    cache = LocalCache()
    path = cache.cache_dir / "news" / td / f"{ticker.replace('.', '_')}.json"
    existing: list[dict[str, Any]] = []
    if path.exists():
        try:
            data = json.loads(path.read_text("utf-8"))
            if isinstance(data, list):
                existing = [item for item in data if isinstance(item, dict)]
        except Exception as exc:
            logger.warning("Failed to read existing news cache for %s: %s", ticker, exc)

    merged = _merge_news_records(existing, records)

    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        path, json.dumps(merged, ensure_ascii=False, indent=2, default=str)
    )
    return str(path)


def save_cached_sector_news(
    sector_name: str,
    records: list[dict[str, Any]],
    trade_date: str | None = None,
) -> str:
    """Merge online sector news into the local date-partitioned cache."""
    td = trade_date or date.today().isoformat()
    cache = LocalCache()
    path = (
        cache.cache_dir
        / "sector_news"
        / td
        / f"{_safe_path_part(sector_name, 'sector')}.json"
    )
    existing: list[dict[str, Any]] = []
    if path.exists():
        try:
            data = json.loads(path.read_text("utf-8"))
            if isinstance(data, list):
                existing = [item for item in data if isinstance(item, dict)]
        except Exception as exc:
            logger.warning(
                "Failed to read existing sector news cache for %s: %s", sector_name, exc
            )

    normalized: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        normalized.append(
            {
                **record,
                "sector_name": record.get("sector_name") or sector_name,
                "news_scope": record.get("news_scope") or "sector",
                "direct_beneficiaries": record.get("direct_beneficiaries")
                or [sector_name],
            }
        )

    merged = _merge_news_records(existing, normalized)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        path, json.dumps(merged, ensure_ascii=False, indent=2, default=str)
    )
    return str(path)


def _merge_news_records(
    existing: list[dict[str, Any]],
    records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in [*existing, *records]:
        if not isinstance(record, dict) or is_noise_news_record(record):
            continue
        key = str(
            record.get("url")
            or record.get("新闻链接")
            or record.get("title")
            or record.get("新闻标题")
            or ""
        )
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(record)
    return merged


def get_cached_etf_spot(trade_date: str | None = None) -> list[dict[str, Any]]:
    """Read cached ETF spot rows for one trade date."""
    td = trade_date or date.today().isoformat()
    cache = LocalCache()
    path = cache.cache_dir / "etf" / f"etf_spot_{td}.json"
    if path.exists():
        data = json.loads(path.read_text("utf-8"))
        if isinstance(data, list):
            return [record for record in data if isinstance(record, dict)]
    return []


def save_cached_etf_spot(
    records: list[dict[str, Any]], trade_date: str | None = None
) -> str:
    """Persist ETF spot rows into the local cache, merging with any existing rows.

    Unlike the news/daily writers, ETF spot used to overwrite the whole file —
    a partial fetch would clobber a previously complete snapshot. New rows are
    merged keyed by ``code`` so a partial refresh never loses coverage.
    """
    td = trade_date or date.today().isoformat()
    cache = LocalCache()
    path = cache.cache_dir / "etf" / f"etf_spot_{td}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: list[dict[str, Any]] = []
    if path.exists():
        try:
            data = json.loads(path.read_text("utf-8"))
            if isinstance(data, list):
                existing = [item for item in data if isinstance(item, dict)]
        except Exception as exc:
            logger.warning("Failed to read existing ETF spot cache: %s", exc)
    merged = _merge_etf_spot(existing, records)
    atomic_write_text(
        path, json.dumps(merged, ensure_ascii=False, indent=2, default=str)
    )
    return str(path)


def _merge_etf_spot(
    existing: list[dict[str, Any]],
    records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """按 code 合并 ETF spot 记录。

    2026-08-12 修复: 原来 existing 优先导致新采集的字段 (如 premium_discount
    从历史 bug 的 null 修复为真实值) 永不覆盖旧值。现在 records (新数据)
    字段优先, 旧记录缺失字段保留 — 既保留部分刷新的覆盖, 又让修复后的
    字段能更新进去。
    """
    merged: dict[str, dict[str, Any]] = {}
    for row in [*existing, *records]:
        if not isinstance(row, dict):
            continue
        key = str(row.get("code") or row.get("raw_code") or "")
        if not key:
            continue
        prev = merged.get(key)
        if prev is None:
            merged[key] = dict(row)
        else:
            # 新记录字段优先 (非 None), 旧记录缺失字段保留
            merged[key] = {
                **prev,
                **{k: v for k, v in row.items() if v is not None},
            }
    return list(merged.values())


def get_cached_etf_daily(
    etf_code: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict[str, Any]]:
    """Read cached ETF daily OHLCV rows from parquet."""
    cache = LocalCache()
    cache_path = (
        cache.cache_dir / "etf" / "daily" / f"{etf_code.replace('.', '_')}.parquet"
    )
    if not cache_path.exists():
        return []
    try:
        frame = pd.read_parquet(cache_path)
        if not frame.empty and start_date and end_date:
            date_col = _daily_date_column(frame)
            if date_col:
                frame[date_col] = pd.to_datetime(frame[date_col], errors="coerce")
                start = pd.to_datetime(_normalize_date(start_date)).date()
                end = pd.to_datetime(_normalize_date(end_date)).date()
                dates = frame[date_col].dt.date
                frame = frame[(dates >= start) & (dates <= end)]
        if frame.empty:
            return []
        # 2026-08-08: 与 ``_records_with_cache_status`` 一致, datetime 列转 ISO
        # 字符串 — DailyBarRecord.trade_date: str schema 要求, 否则 vendor_router
        # 的 get_etf_daily/local_cache 校验失败 → VendorFatalError 断整条路由链。
        frame = frame.copy()
        for col in frame.columns:
            if pd.api.types.is_datetime64_any_dtype(frame[col]):
                frame[col] = frame[col].dt.strftime("%Y-%m-%d")
        return frame.to_dict("records")
    except Exception as exc:
        logger.warning("Failed to read ETF daily cache for %s: %s", etf_code, exc)
        return []


def save_cached_etf_daily(etf_code: str, records: list[dict[str, Any]]) -> str:
    """Merge online ETF daily rows into the local parquet cache."""
    cache = LocalCache()
    cache_path = (
        cache.cache_dir / "etf" / "daily" / f"{etf_code.replace('.', '_')}.parquet"
    )
    fetched = pd.DataFrame(records)
    if fetched.empty:
        return str(cache_path)
    fetched["code"] = etf_code
    existing = pd.DataFrame()
    if cache_path.exists():
        try:
            existing = pd.read_parquet(cache_path)
        except Exception as exc:
            logger.warning(
                "Failed to read existing ETF daily cache for %s: %s", etf_code, exc
            )
    merged = cache._merge_daily_frames(existing, fetched)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    merged.to_parquet(cache_path, index=False)
    DailyStore(cache.cache_dir).merge_and_upsert(etf_code, merged.to_dict("records"))
    return str(cache_path)


def get_cached_northbound_top10(trade_date: str | None = None) -> list[dict[str, Any]]:
    """Read cached northbound top-10 turnover data.

    Fallback: 如果当日缓存不存在, 向前查找最近 5 天的缓存文件,
    返回时附带 ``_fallback_date`` 标记以便上层区分新鲜/陈旧数据。
    """
    from datetime import datetime as _dt, timedelta as _td

    td = trade_date or date.today().isoformat()
    cache = LocalCache()
    # 2026-08-10 (ADR-0031 一致性): 写入端 proxy 显式命名 `_proxy.json`,
    # 读端必须优先读 proxy 名 (否则写新名没人读 = 生产断链), 再兼容旧名。
    candidates = [
        cache.cache_dir / f"northbound_top10_{td}_proxy.json",
        cache.cache_dir / f"northbound_top10_{td}.json",
        cache.cache_dir / f"northbound_{td}.json",
    ]
    for path in candidates:
        if path.exists():
            data = json.loads(path.read_text("utf-8"))
            if isinstance(data, list):
                return data
            if isinstance(data, dict):
                rows = data.get("top10") or data.get("records") or data.get("data")
                if isinstance(rows, list):
                    return rows

    # ── Fallback: 向前查找最近 5 天 ──
    try:
        base = _dt.fromisoformat(td).date()
    except ValueError:
        return []
    for offset in range(1, 6):
        prev = (base - _td(days=offset)).isoformat()
        for prefix in (
            "northbound_top10_",
            "northbound_",
        ):
            for suffix in ("_proxy.json", ".json"):
                prev_path = cache.cache_dir / f"{prefix}{prev}{suffix}"
            if prev_path.exists():
                try:
                    data = json.loads(prev_path.read_text("utf-8"))
                    rows: list[dict[str, Any]] | None = None
                    if isinstance(data, list):
                        rows = data
                    elif isinstance(data, dict):
                        rows = (
                            data.get("top10") or data.get("records") or data.get("data")
                        )
                    if isinstance(rows, list) and rows:
                        logger.info(
                            "get_cached_northbound_top10: %s 缺失, 回退到 %s (%d 条)",
                            td,
                            prev,
                            len(rows),
                        )
                        # 标记为回退数据, 供上层审计
                        for item in rows:
                            if isinstance(item, dict):
                                item["_fallback_date"] = prev
                        return rows
                except Exception:
                    continue
    return []


def get_cached_sector_news(
    sector_name: str, trade_date: str | None = None
) -> list[dict[str, Any]]:
    """Read cached sector news from local storage."""
    td = trade_date or date.today().isoformat()
    cache = LocalCache()
    path = (
        cache.cache_dir
        / "sector_news"
        / td
        / f"{_safe_path_part(sector_name, 'sector')}.json"
    )
    if path.exists():
        data = json.loads(path.read_text("utf-8"))
        if isinstance(data, list):
            return [
                _coerce_cached_news_record(record)
                for record in data
                if isinstance(record, dict) and not is_noise_news_record(record)
            ]
    return []


def get_cached_financial(ticker: str) -> list[dict[str, Any]]:
    """Read cached financial records for one ticker."""
    candidates = [
        LocalCache().cache_dir / "financial" / f"{ticker.replace('.', '_')}.json",
        _workspace_cache_dir() / "financial" / f"{ticker.replace('.', '_')}.json",
    ]
    for path in candidates:
        if path.exists():
            data = json.loads(path.read_text("utf-8"))
            if isinstance(data, list):
                return data
    return []


def get_cached_sector_valuation(
    sector_name: str, trade_date: str | None = None
) -> dict[str, Any]:
    """Read cached sector valuation (tushare daily_basic aggregation, 2026-08-08).

    返回 ``sector_valuation_<date>.json`` 里该行业的聚合记录:
    ``pe_ttm_median / pe_ttm_mean / pb_median / sample_count / pe_percentile``
    (pe_percentile 为行业间横截面分位)。无缓存/文件损坏 → {}。

    2026-08-09: 支持模糊/别名匹配 — 东财板块命名与用户口语不一致
    ("证券" 在缓存里可能是 "券商概念"/"参股券商"), 精确查不到时
    按关键词包含匹配兜底。
    """
    td = trade_date or date.today().isoformat()
    path = LocalCache().cache_dir / f"sector_valuation_{td}.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    rec = data.get(sector_name)
    if not isinstance(rec, dict) or not rec:
        # 2026-08-09: 模糊匹配 — 用户说"证券板块", 缓存 key 可能是
        # "券商概念" / "参股券商" / "资本市场服务" 等 (东财概念板块命名)。
        rec = _match_sector_valuation(data, sector_name)
    if not isinstance(rec, dict) or not rec:
        return {}
    meta = data.get("_meta") or {}
    return {
        **rec,
        "trade_date": str(meta.get("trade_date") or td),
        "data_source": str(meta.get("data_source") or ""),
    }


def _match_sector_valuation(data: dict, sector_name: str) -> dict | None:
    """按关键词在缓存里找匹配的板块估值记录 (2026-08-09).

    匹配优先级: 别名关键词 (证券↔券商) > 双向包含 > None。
    """
    name = (sector_name or "").strip()
    if not name:
        return None
    # 别名: 口语板块名 → 缓存 key 常见关键词
    alias_keywords = {
        "证券": ("券商", "证券", "资本市场"),
        "券商": ("券商", "证券"),
        # 2026-08-10: 概念/题材板块 → 行业估值兜底 — 腾讯行业估值缓存只覆盖
        # 申万/行业分类, 不含东财概念板块 (养殖业/医疗服务/创新药等)。
        # 查不到原名时用语义最近的行业估值, 供 Risk 估值过热/Analysis 分位判断。
        "养殖业": ("农业综合", "渔业"),
        "养殖": ("农业综合", "渔业"),
        "畜牧": ("农业综合", "农牧"),
        "猪肉": ("农业综合", "食品"),
        "农牧饲渔": ("农业综合", "渔业"),
        "水产养殖": ("渔业", "农业综合"),
        "医疗服务": ("医疗保健", "医疗服务"),
        "医疗": ("医疗保健", "医疗器械", "医疗服务"),
        "医疗器械": ("医疗器械", "医疗保健"),
        "创新药": ("生物制药", "化学制药"),
        "生物医药": ("生物制药", "生物制品"),
        "CAR-T": ("生物制药", "化学制药"),
        "中药": ("中成药", "中药"),
        "乳业": ("食品", "软饮料"),
        "食品饮料": ("食品", "软饮料"),
    }
    keywords = alias_keywords.get(name)
    if keywords:
        for key, rec in data.items():
            if isinstance(rec, dict) and any(k in key for k in keywords):
                return rec
    # 双向包含
    for key, rec in data.items():
        if not isinstance(rec, dict):
            continue
        if name in key or key in name:
            return rec
    return None


def save_cached_financial(ticker: str, records: list[dict[str, Any]]) -> str:
    """Persist financial records for one ticker into local cache."""
    candidates = [
        LocalCache().cache_dir / "financial",
        _workspace_cache_dir() / "financial",
    ]
    payload = json.dumps(records, ensure_ascii=False, indent=2)
    last_error: Exception | None = None
    for directory in candidates:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / f"{ticker.replace('.', '_')}.json"
            atomic_write_text(path, payload)
            return str(path)
        except PermissionError as exc:
            last_error = exc
            continue
    if last_error is not None:
        raise last_error
    raise PermissionError("failed to persist cached financial records")


def get_cached_risk_snapshot(trade_date: str | None = None) -> dict[str, Any]:
    """Read cached daily risk snapshot, falling back to most recent available date."""
    path = _nearest_cache_file("risk_*.json", trade_date)
    if path and path.exists():
        data = json.loads(path.read_text("utf-8"))
        if isinstance(data, dict):
            return data
    return {
        "st_status": [],
        "suspended": [],
        "delisting": [],
    }


def _safe_path_part(value: str, fallback: str) -> str:
    safe = _SAFE_PATH_PART.sub("_", value).strip("._")
    return safe or fallback


def _daily_date_column(df: pd.DataFrame) -> str | None:
    for candidate in ("trade_date", "datetime", "date"):
        if candidate in df.columns:
            return candidate
    return None


_DAILY_NUMERIC_COLUMNS = (
    "open",
    "high",
    "low",
    "close",
    "preclose",
    "pre_close",
    "volume",
    "amount",
    "pct_chg",
    "pctChg",
    "turn",
)


def _coerce_numeric_columns(df: pd.DataFrame) -> pd.DataFrame:
    """把日线数值列转成数值类型。

    baostock 返回的 open/close/amount 等都是字符串, 直接入 parquet 后
    列类型变成 str。pandas 3 + pyarrow 下对字符串列做算术 (如
    ``_scale_changed`` 里的 ``.abs()``) 会抛
    ``ArrowNotImplementedError: Function 'abs_checked' has no kernel...``。
    统一在读写时转成数值, 修复在线修复 / 除权重标度路径。
    """
    if df is None or df.empty:
        return df
    for col in _DAILY_NUMERIC_COLUMNS:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


_DAILY_COLUMN_RENAME = {
    "date": "trade_date",
    "pctChg": "pct_chg",
    "turn": "turnover_rate",
    "preclose": "pre_close",
}


def _canonicalize_daily_df(df: pd.DataFrame) -> pd.DataFrame:
    """把 baostock 风格列名 (date/pctChg/turn/preclose) 归一到 canonical,
    与 SQLite ``daily_bars`` 表 / ``DailyStore`` 读出的列保持一致。"""
    if df is None or df.empty:
        return df
    df = df.copy()
    rename = {k: v for k, v in _DAILY_COLUMN_RENAME.items() if k in df.columns}
    if rename:
        df = df.rename(columns=rename)
    return _coerce_numeric_columns(df)


def _normalize_date(value: str) -> str:
    raw = str(value)
    if len(raw) == 8 and raw.isdigit():
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return raw
