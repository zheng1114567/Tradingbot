"""DailyStore — SQLite 日线存储 (替代"一 ticker 一 parquet")。

解决 parquet 非原子写导致的并发竞态 (读到半写文件 / last-writer-wins 丢数据),
提供原子写 / 事务 / 跨 ticker 单查询。仅迁 daily 数据; 板块/sector 保持 JSON。

并发模型:
- 写: 进程级 ``threading.RLock`` 串行化 + ``BEGIN IMMEDIATE`` 事务 (跨进程也串行)。
- 读: 每次调用临时连接 (SQLite connect 本地约 µs), WAL 允许读写并发。
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from ..config import config

logger = logging.getLogger(__name__)

# canonical 数值列 (供应商异形键在 _normalize_record 里映射)
_DAILY_COLUMNS = [
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "amplitude",
    "pct_chg",
    "change",
    "turnover_rate",
    "pre_close",
]

_FIELD_ALIASES = {
    "trade_date": ("date", "datetime"),
    "pct_chg": ("pctChg", "change_pct"),
    "turnover_rate": ("turn",),
    "pre_close": ("preclose",),
}

_INSERT_SQL = (
    "INSERT OR REPLACE INTO daily_bars "
    "(ticker, trade_date, open, high, low, close, volume, amount, "
    " amplitude, pct_chg, change, turnover_rate, pre_close, data_source) "
    "VALUES (:ticker, :trade_date, :open, :high, :low, :close, :volume, :amount, "
    "        :amplitude, :pct_chg, :change, :turnover_rate, :pre_close, :data_source)"
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_bars (
    ticker TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL,
    volume REAL, amount REAL,
    amplitude REAL, pct_chg REAL, change REAL, turnover_rate REAL,
    pre_close REAL,
    data_source TEXT,
    PRIMARY KEY (ticker, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_daily_trade_date ON daily_bars(trade_date);
"""

_WRITE_LOCK = threading.RLock()


def _to_date_str(value: Any) -> str | None:
    """把 Timestamp / datetime / '2026-08-05' / '20260805' 归一到 YYYY-MM-DD。"""
    if value is None:
        return None
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return None


def _coerce_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def normalize_record(raw: dict[str, Any], ticker: str) -> dict[str, Any] | None:
    """把任意供应商/parquet 形状的记录归一成 canonical daily_bars 行。"""
    if not isinstance(raw, dict):
        return None
    td = _to_date_str(raw.get("trade_date") or raw.get("date") or raw.get("datetime"))
    if not td:
        return None
    out: dict[str, Any] = {
        "ticker": str(ticker or raw.get("code") or ""),
        "trade_date": td,
        "data_source": str(raw.get("data_source") or ""),
    }
    for col in _DAILY_COLUMNS:
        value = raw.get(col)
        if value is None:
            for alias in _FIELD_ALIASES.get(col, ()):
                if alias in raw:
                    value = raw[alias]
                    break
        out[col] = _coerce_float(value)
    return out


class DailyStore:
    """SQLite 日线存储。缓存目录 ``local_cache/daily.db``, 表 ``daily_bars``。"""

    # 2026-08-10 (用户反馈): 进程内全量迁移完成标记 — parquet 文件数不变时
    # 跳过重复全量迁移 (防止每次批量读触发 5799 文件扫描阻塞)。
    _migrated_parquet_count: int = -1

    def __init__(self, cache_dir: str | Path | None = None) -> None:
        self.cache_dir = Path(
            cache_dir or (Path(config.get("results_dir")) / "local_cache")
        )
        self.db_path = self.cache_dir / "daily.db"
        self._write_conn: sqlite3.Connection | None = None
        self._init_db()

    # ------------------------------------------------------------------
    # 连接管理
    # ------------------------------------------------------------------
    def _init_db(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        with _WRITE_LOCK:
            conn = self._write_connection()
            conn.executescript(_SCHEMA)
            conn.commit()

    def _write_connection(self) -> sqlite3.Connection:
        if self._write_conn is None:
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=5000")
            self._write_conn = conn
        return self._write_conn

    def _read_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def close(self) -> None:
        with _WRITE_LOCK:
            if self._write_conn is not None:
                try:
                    self._write_conn.close()
                except sqlite3.Error:  # pragma: no cover
                    pass
                self._write_conn = None

    # ------------------------------------------------------------------
    # 写
    # ------------------------------------------------------------------
    def upsert(self, ticker: str, rows: Iterable[dict[str, Any]]) -> int:
        """INSERT OR REPLACE 批量写入; 同 (ticker, trade_date) 覆盖。"""
        normalized = [
            rec for rec in (normalize_record(raw, ticker) for raw in rows) if rec
        ]
        if not normalized:
            return 0
        with _WRITE_LOCK:
            conn = self._write_connection()
            conn.executemany(_INSERT_SQL, normalized)
            conn.commit()
        return len(normalized)

    def merge_and_upsert(self, ticker: str, rows: Iterable[dict[str, Any]]) -> int:
        """读-改-写安全: BEGIN IMMEDIATE 串行化后 upsert, 防并发丢行。

        INSERT OR REPLACE 以 (ticker, trade_date) 为键, 重叠日期以新值为准,
        非重叠的既有行天然保留 —— 即"DB 即合并点", 无需显式 read-merge。
        """
        normalized = [
            rec for rec in (normalize_record(raw, ticker) for raw in rows) if rec
        ]
        if not normalized:
            return 0
        with _WRITE_LOCK:
            conn = self._write_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.executemany(_INSERT_SQL, normalized)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return len(normalized)

    def replace_all(self, ticker: str, rows: Iterable[dict[str, Any]]) -> int:
        """清空该 ticker 后全量写入 (qfq 重标度重建用), 单事务。"""
        normalized = [
            rec for rec in (normalize_record(raw, ticker) for raw in rows) if rec
        ]
        with _WRITE_LOCK:
            conn = self._write_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM daily_bars WHERE ticker=?", (ticker,))
                if normalized:
                    conn.executemany(_INSERT_SQL, normalized)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return len(normalized)

    # ------------------------------------------------------------------
    # 读
    # ------------------------------------------------------------------
    def read_range(
        self,
        ticker: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        """返回该 ticker 在 [start, end] 内的日线, canonical 列, trade_date 为 datetime。"""
        sql = "SELECT * FROM daily_bars WHERE ticker=?"
        params: list[Any] = [ticker]
        if start_date:
            sql += " AND trade_date>=?"
            params.append(_to_date_str(start_date))
        if end_date:
            sql += " AND trade_date<=?"
            params.append(_to_date_str(end_date))
        sql += " ORDER BY trade_date"
        return self._query_df(sql, params)

    def read_universe(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        """跨 ticker 单查询 (批量读方用): 全部 ticker 在 [start, end] 内的日线。"""
        sql = "SELECT * FROM daily_bars"
        params: list[Any] = []
        where = []
        if start_date:
            where.append("trade_date>=?")
            params.append(_to_date_str(start_date))
        if end_date:
            where.append("trade_date<=?")
            params.append(_to_date_str(end_date))
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY ticker, trade_date"
        return self._query_df(sql, params)

    def _query_df(self, sql: str, params: list[Any]) -> pd.DataFrame:
        conn = self._read_connection()
        try:
            df = pd.read_sql_query(sql, conn, params=params)
        finally:
            conn.close()
        if df.empty:
            return df
        if "trade_date" in df.columns:
            df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce")
        for col in _DAILY_COLUMNS:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        return df

    def has(self, ticker: str, trade_date: str | None = None) -> bool:
        conn = self._read_connection()
        try:
            if trade_date:
                row = conn.execute(
                    "SELECT 1 FROM daily_bars WHERE ticker=? AND trade_date=?",
                    (ticker, _to_date_str(trade_date)),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT 1 FROM daily_bars WHERE ticker=? LIMIT 1", (ticker,)
                ).fetchone()
            return row is not None
        finally:
            conn.close()

    def count(self, ticker: str | None = None) -> int:
        conn = self._read_connection()
        try:
            if ticker:
                row = conn.execute(
                    "SELECT COUNT(*) FROM daily_bars WHERE ticker=?", (ticker,)
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) FROM daily_bars").fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()

    def tickers(self) -> list[str]:
        conn = self._read_connection()
        try:
            rows = conn.execute("SELECT DISTINCT ticker FROM daily_bars").fetchall()
            return [row[0] for row in rows]
        finally:
            conn.close()

    def covers(self, ticker: str, trade_date: str) -> bool:
        """该 ticker 是否有覆盖指定交易日的行。"""
        return self.has(ticker, trade_date)

    def tickers_covering(self, trade_date: str) -> set[str]:
        """一次查询返回覆盖指定交易日的全部 ticker 集合 (批量场景用).

        2026-08-14 (web 卡死修复): cache readiness 曾对每个 ticker 单独
        ``has()`` (6ms × 6361 ≈ 38s) — 改为单条 ``SELECT DISTINCT`` 秒级
        返回, 与 ``_daily_manifest_check`` / ``_daily_cache_covers_trade_date``
        批量统计配套。
        """
        conn = self._read_connection()
        try:
            rows = conn.execute(
                "SELECT DISTINCT ticker FROM daily_bars WHERE trade_date=?",
                (_to_date_str(trade_date),),
            ).fetchall()
            return {row[0] for row in rows}
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # 惰性迁移 (parquet → SQLite)
    # ------------------------------------------------------------------
    def ensure_migrated(self, ticker: str) -> bool:
        """SQLite 无该 ticker 且 parquet 存在 → 一次性迁入。返回是否发生迁移。"""
        if self.has(ticker):
            return False
        parquet = self.cache_dir / "daily" / f"{ticker.replace('.', '_')}.parquet"
        if not parquet.exists():
            return False
        try:
            df = pd.read_parquet(parquet)
        except Exception as exc:  # pragma: no cover - 坏文件按无缓存处理
            logger.warning("migrate %s: parquet read failed: %s", ticker, exc)
            return False
        if df is None or df.empty:
            return False
        inserted = self.upsert(ticker, df.to_dict("records"))
        # 2026-08-10 (用户反馈: 迁移日志刷屏): 单只迁移细节降 debug,
        # 批量完成汇总仍 INFO。
        logger.debug("daily migrated parquet→sqlite: %s (%d rows)", ticker, inserted)
        return inserted > 0

    def ensure_all_migrated(self) -> int:
        """把 ``daily/*.parquet`` 中 SQLite 缺失的 ticker 一次性全量迁入。

        批量读方 (breadth/short_term_signals/northbound proxy) 在 SQLite 主读
        前调用, 保证看到完整 universe。2026-08-10 (用户反馈: "回答完了还在
        接收数据/迁移刷屏"): parquet 文件数不变时跳过全量迁移 (进程内标记),
        避免每次读触发 5799 文件扫描 + 逐只迁移阻塞。新增 parquet 会重扫。
        """
        daily_dir = self.cache_dir / "daily"
        if not daily_dir.exists():
            return 0
        files = sorted(daily_dir.glob("*.parquet"))
        if len(files) == DailyStore._migrated_parquet_count:
            return 0
        existing = set(self.tickers())
        migrated = 0
        for path in files:
            ticker = path.stem.replace("_", ".")
            if not ticker or ticker in existing:
                continue
            try:
                if self.ensure_migrated(ticker):
                    migrated += 1
            except Exception as exc:  # pragma: no cover
                logger.warning("migrate %s failed: %s", ticker, exc)
        DailyStore._migrated_parquet_count = len(files)
        if migrated:
            logger.info("daily bulk migration: %d tickers → sqlite", migrated)
        return migrated


__all__ = ["DailyStore", "normalize_record"]
