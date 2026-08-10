"""DataPrep React agent 的确定性采集工具 (白名单, 无 vendor 层).

设计约束 (spec 2026-08-06 §7): LLM 只能通过这些工具触发采集,
工具内部仍是确定性供应商链 (DataCoordinator / scanner / cache_readiness)。
LLM 直接调 vendor 层 (akshare/baostock/mootdx) = 违规, 由 registry 白名单拒绝。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def check_cache_readiness(trade_date: str = "") -> dict[str, Any]:
    """返回本地缓存就绪快照 (status/score/items/remediation). 只读, 不采集."""
    from ..data_agent import cache_readiness

    td = trade_date or _today_iso()
    try:
        return cache_readiness.build_local_cache_readiness(td)
    except Exception as exc:  # pragma: no cover - 防御
        logger.warning("check_cache_readiness failed: %s", exc)
        return {
            "status": "unknown",
            "score": 0,
            "items": [],
            "remediation": [f"readiness 检查失败: {exc}"],
        }


def check_data_health(domain: str = "") -> dict[str, Any]:
    """返回日线 (daily) 数据质量健康快照 (可用/降级/失败). 只读.

    注意: 本工具只检查**日线 OHLCV 数据质量** (null/重复/异常涨跌),
    不检查板块/新闻/北向等非日线域 — 那些域的覆盖请用 check_cache_readiness
    / get_coverage_report。``domain`` 空或 "daily"/"etf_daily" 时返回日线
    全量质量快照; 传入 ticker 代码 (如 "600519") 时只统计该 ticker 的日线。
    不要传板块/新闻/北向域名 (board_index/news/northbound 等) — 它们不是
    日线, 会返回空。
    """
    from ..data_agent import data_health
    from ..data_agent.cache_manifest import CacheManifest
    from ..data_agent.local_cache import LocalCache, get_cached_daily

    domain_key = (domain or "").strip().lower()
    # domain 语义 (2026-08-08 修复): LLM 按"数据域"理解参数 (domain=daily /
    # etf_daily / 空) — 这些域名时返回日线全量健康, 不过滤 ticker;
    # 其余值按旧语义当 ticker 子串过滤 (domain="600519" 查单票)。
    _daily_domains = {"", "daily", "etf_daily", "daily_manifest"}
    is_domain_mode = domain_key in _daily_domains
    try:
        manifest = CacheManifest(LocalCache().cache_dir)
        records: list[dict[str, Any]] = []
        # daily 缓存主存是 SQLite (daily.db) + parquet 双写, manifest 的 daily
        # 条目指向 per-ticker parquet (二进制) — 不能按旧 JSON 格式 read_text,
        # 走 get_cached_daily 只读路径 (SQLite 主读 + parquet 惰性迁移兜底,
        # 不触发任何 vendor 网络调用)。汇总所有匹配的 daily 条目记录。
        for entry in manifest.entries.values():
            if entry.kind != "daily":
                continue
            if not is_domain_mode and domain_key not in entry.ticker.lower():
                continue
            try:
                rows = get_cached_daily(entry.ticker, allow_online_repair=False)
            except Exception:  # pragma: no cover - 单 ticker 失败不阻塞全局
                continue
            if isinstance(rows, list):
                records.extend(rows)
        report = data_health.build_daily_health_report(
            records, cache_entry={"domain": domain_key or "daily"}
        )
        report["domain"] = domain_key or "daily"
        return report
    except Exception as exc:  # pragma: no cover - 防御
        logger.warning("check_data_health failed: %s", exc)
        return {
            "domain": domain_key or "daily",
            "status": "unknown",
            "detail": str(exc),
        }


def trigger_data_collection(
    trade_date: str = "", domains: str = "", **_kwargs: Any
) -> dict[str, Any]:
    """触发确定性采集 (DataCoordinator.refresh), 返回采集报告.

    进度条由 console 层的日志桥 (`_stream_build_cache_progress`) 转发,
    工具本身只负责触发并返回结果。
    """
    from ..data_agent.data_coordinator import DataCoordinator

    td = trade_date or _today_iso()
    try:
        coord = DataCoordinator()
        report = coord.refresh(trade_date=td)
        errors_raw = getattr(report, "errors", None)
        return {
            "status": "ok" if not getattr(report, "errors", None) else "degraded",
            "trade_date": td,
            # RefreshReport.refreshed 是 bool; 旧代码 list(bool) 抛
            # 'bool' object is not iterable, 这里显式转 bool。
            "refreshed": bool(getattr(report, "refreshed", False)),
            # RefreshReport 无 errors 字段; 防御: 非 list/tuple (如 bool) 一律按空。
            "errors": [
                str(e)
                for e in (errors_raw if isinstance(errors_raw, (list, tuple)) else [])
            ][:20],
            "detail": str(report),
        }
    except Exception as exc:  # pragma: no cover - 防御
        logger.warning("trigger_data_collection failed: %s", exc)
        return {"status": "failed", "trade_date": td, "detail": str(exc)}


def sync_full_market_daily(
    trade_date: str = "", workers: int = 16, days_back: int = 30, **_kwargs: Any
) -> dict[str, Any]:
    """拉全市场 A 股日线 (mootdx 通达信 TCP 并行, 不封 IP, 增量跳过已有).

    2026-08-10 (a-stock-data 调研落地): 东财 push2his 被 DPI 屏蔽、baostock 挂、
    akshare 新浪 1.6s/只 — mootdx 通达信 8 线程实测 43ms/只, 全市场 5000 只 ≈ 3 分钟。
    数据落 ``local_cache/daily/{code}.parquet``, 供成分股聚合算历史板块排名。
    调用会阻塞数分钟 (并行拉取); 返回统计。
    """
    from ..data_agent.build_cache import (
        _cache_full_market_daily,
        _cache_full_market_etf_daily,
        _full_market_codes,
    )
    from ..data_agent.local_cache import LocalCache

    td = trade_date or _today_iso()
    try:
        cache_dir = LocalCache().cache_dir
        total = len(_full_market_codes(cache_dir))
        ok = _cache_full_market_daily(
            cache_dir, td, workers=max(4, min(int(workers or 16), 32)), days_back=days_back
        )
        # 2026-08-10: ETF 日线也全量补 (腾讯 fqkline, 不封 IP) — 512010 等候选
        # ETF 此前缺日线 (build 只 top 300), DataAgent 全量补齐。
        etf_ok = _cache_full_market_etf_daily(
            cache_dir,
            td,
            workers=max(4, min(int(workers or 16), 32)),
            days_back=270,
        )
        return {
            "status": "ok",
            "trade_date": td,
            "synced": ok,
            "etf_synced": etf_ok,
            "total_market": total,
            "note": (
                "mootdx 通达信并行拉 A 股日线 + 腾讯 fqkline 拉 ETF 日线 "
                "(均不封 IP); 增量跳过已有; 供成分股聚合/候选 ETF 分析使用"
            ),
        }
    except Exception as exc:  # noqa: BLE001 - 防御
        logger.warning("sync_full_market_daily failed: %s", exc)
        return {"status": "failed", "trade_date": td, "detail": str(exc)}


def get_coverage_report(trade_date: str = "") -> dict[str, Any]:
    """汇总覆盖/缺口 (readiness + health), 供 LLM 写报告用. 只读."""
    readiness = check_cache_readiness(trade_date)
    health = check_data_health()
    items = readiness.get("items") or []
    return {
        "trade_date": trade_date or _today_iso(),
        "readiness": readiness,
        "health": health,
        "coverage_score": readiness.get("score", 0),
        # 只有 required 缓存**缺失** (文件不存在) 才阻断 DataPrep。warn
        # (文件存在但 0 记录 = 数据源为空) 与 optional 域缺失只降低解释力，
        # 交给 worker 明确标注"数据不足"并降级分析 — 2026-08-13 probe 修复。
        "gaps": [
            item.get("id")
            for item in items
            if item.get("required") is True and item.get("status") == "missing"
        ],
        "degraded": [
            item.get("id")
            for item in items
            if item.get("status") in ("missing", "warn") and item.get("required") is not True
        ],
    }


def _today_iso() -> str:
    from datetime import date

    return date.today().isoformat()
