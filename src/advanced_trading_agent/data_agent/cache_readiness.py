"""Local cache readiness checks for market-hotspot analysis.

The checks in this module are intentionally read-only. They inspect local cache
files and the daily cache manifest so the UI can warn about missing data before
starting a vendor/LLM-backed analysis run.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import config
from .trading_calendar import resolve_market_trade_date

# 2026-08-14 (web 卡死修复): readiness 快照 TTL 缓存 (key=(td, cache_dir,...)).
# 前端 health 高频轮询 + 全目录 parquet 扫描 35s/次, 60s 缓存消灭重复扫描。
_READINESS_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_READINESS_TTL_S = 60.0


@dataclass(frozen=True)
class CacheCheck:
    id: str
    label: str
    status: str
    required: bool
    count: int = 0
    path: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "status": self.status,
            "required": self.required,
            "count": self.count,
            "path": self.path,
            "detail": self.detail,
        }


def build_local_cache_readiness(
    trade_date: str | None = None,
    *,
    output_dir: str | Path | None = None,
    require_news: bool = False,
    min_daily_files: int = 80,
) -> dict[str, Any]:
    """Return a local-only readiness snapshot for market-wide hotspot scans.

    2026-08-14 (web 卡死修复): 结果 TTL 缓存 — 本函数会遍历 daily 目录
    6397 个 parquet (首次 ~35s), 前端 health 轮询高频触发时曾反复冻结事件
    循环。60s 内同 (td, cache_dir) 直接返回缓存快照; 过期重算。调用方
    (api_data_health) 已丢线程池, 配合此缓存首次之后的调用几乎零成本。
    """
    _now = time.monotonic()
    td = resolve_market_trade_date(trade_date)
    cache_dir = Path(output_dir or config.get("results_dir")) / "local_cache"
    _ckey = (td, str(cache_dir), require_news, min_daily_files)
    _cached = _READINESS_CACHE.get(_ckey)
    if _cached is not None and _now - _cached[0] < _READINESS_TTL_S:
        return _cached[1]

    checks = [
        _file_check(
            "board_index", "板块成分索引", cache_dir / "board_index.json", required=True
        ),
        _file_check(
            "sector_ranking",
            "当日板块排名",
            cache_dir / f"sector_ranking_{td}.json",
            required=True,
        ),
        _file_check(
            "sector_cache",
            "板块原始缓存",
            cache_dir / f"sector_cache_{td}.json",
            required=False,
        ),
        _file_check(
            "market_breadth",
            "市场涨跌家数",
            cache_dir / f"market_breadth_{td}.json",
            required=False,
        ),
        _file_check(
            "limit_up", "涨停梯队", cache_dir / f"limit_up_{td}.json", required=True
        ),
        _file_check(
            "dragon_tiger",
            "龙虎榜/游资",
            cache_dir / f"dragon_tiger_{td}.json",
            required=True,
        ),
        _file_check(
            "northbound",
            "北向资金 Top10",
            cache_dir / f"northbound_top10_{td}.json",
            required=True,
        ),
        _file_check(
            "risk_snapshot", "风险快照", cache_dir / f"risk_{td}.json", required=True
        ),
        _file_check(
            "short_term_signals",
            "短线信号",
            cache_dir / f"short_term_signals_{td}.json",
            required=False,
        ),
        _daily_manifest_check(cache_dir, td, min_daily_files=min_daily_files),
        # 2026-08-12 (P1-2): worker 注入层 (market_hotspot.py) 依赖的 ETF / 估值
        # 域此前不在 readiness 里 → DataPrep 判 ready 但 Risk 流动性 / Analysis
        # 动量 / 估值注入可能全缺。etf_spot 是 Risk 否决的硬输入 → required;
        # 其余有实时回退或工具兜底 → optional。
        _file_check(
            "etf_spot",
            "ETF 行情快照",
            cache_dir / "etf" / f"etf_spot_{td}.json",
            required=True,
        ),
        _etf_daily_check(cache_dir, td),
        _file_check(
            "industry_map",
            "板块→成分映射",
            cache_dir / "industry_map.json",
            required=False,
        ),
        _file_check(
            "sector_valuation",
            "板块估值分位",
            cache_dir / f"sector_valuation_{td}.json",
            required=False,
        ),
        _directory_check(
            "news", "个股新闻缓存", cache_dir / "news" / td, required=require_news
        ),
        _directory_check(
            "sector_news",
            "板块新闻缓存",
            cache_dir / "sector_news" / td,
            required=require_news,
        ),
    ]
    required = [item for item in checks if item.required]
    ok_required = sum(1 for item in required if item.status == "ok")
    warn_required = sum(1 for item in required if item.status == "warn")
    missing_required = sum(1 for item in required if item.status == "missing")

    if missing_required:
        status = "missing_required"
    elif warn_required:
        status = "degraded"
    else:
        status = "ready"

    score = int(
        round((ok_required + warn_required * 0.5) / max(len(required), 1) * 100)
    )
    result = {
        "trade_date": td,
        "cache_dir": str(cache_dir),
        "status": status,
        "score": score,
        "required_ok": ok_required,
        "required_count": len(required),
        "missing_required": [item.id for item in required if item.status == "missing"],
        "items": [item.to_dict() for item in checks],
        "remediation": _remediation(td, checks),
    }
    _READINESS_CACHE[_ckey] = (_now, result)
    return result


def _file_check(id_: str, label: str, path: Path, *, required: bool) -> CacheCheck:
    # 2026-08-10 (ADR-0031 一致性): proxy 显式命名时兼容 `_proxy.json` 别名。
    if not path.exists():
        proxy_path = Path(str(path) + "_proxy.json")
        if proxy_path.exists():
            path = proxy_path
    if not path.exists():
        return CacheCheck(
            id_, label, "missing", required, path=str(path), detail="文件不存在"
        )
    count = _json_count(path)
    status = "ok" if count else "warn"
    detail = f"{count} 条记录" if count else "文件存在但没有可计数记录"
    return CacheCheck(
        id_, label, status, required, count=count, path=str(path), detail=detail
    )


def _directory_check(id_: str, label: str, path: Path, *, required: bool) -> CacheCheck:
    files = sorted(path.glob("*.json")) if path.exists() else []
    data_files = [item for item in files if item.name != "_cache_status.json"]
    if data_files:
        return CacheCheck(
            id_,
            label,
            "ok",
            required,
            count=len(data_files),
            path=str(path),
            detail="已有本地新闻缓存",
        )
    if (path / "_cache_status.json").exists():
        return CacheCheck(
            id_,
            label,
            "warn",
            required,
            count=0,
            path=str(path),
            detail="已尝试缓存，但未落地新闻文件",
        )
    return CacheCheck(
        id_, label, "missing", required, path=str(path), detail="目录或缓存文件不存在"
    )


def _daily_manifest_check(
    cache_dir: Path, trade_date: str, *, min_daily_files: int
) -> CacheCheck:
    """候选逐票日线: 统计 daily 目录里覆盖 *trade_date* 的 parquet 数量。

    2026-08-08 修复: 原实现只统计 cache_manifest.json 的 daily 条目 (build 写入
    的子集, 104/603), 与真实缓存 (512/603 覆盖当日) 严重不符 → build 判 ready
    但 readiness 判 warn → DataPrep 永远 insufficient, 圆桌无法触发。
    现与 build ``_cache_ready`` (``_daily_cache_covers_trade_date``) 用同一
    数据源 (daily/*.parquet 全量) 统计覆盖数。
    """
    from .build_cache import _daily_file_covers

    daily_dir = cache_dir / "daily"
    if not daily_dir.exists():
        return CacheCheck(
            "daily_manifest",
            "候选逐票日线",
            "missing",
            True,
            path=str(daily_dir),
            detail="daily 目录不存在",
        )
    try:
        # 2026-08-14 (web 卡死修复): SQLite 主读 — DailyStore.covers 是单行
        # SQL 查询 (~0.1ms/ticker), 替代逐个 pd.read_parquet 全量展开
        # (5799 文件 ≈ 37s → 冻结事件循环)。SQLite 缺该 ticker 时回退
        # parquet + _daily_file_covers 进程级缓存。
        from .daily_store import DailyStore

        store = DailyStore(cache_dir)
        store.ensure_all_migrated()  # parquet → sqlite 惰性迁移 (进程内标记跳过)
        # 批量: 单条 SELECT DISTINCT 拿到覆盖目标日的全部 ticker (秒级)
        covering = store.tickers_covering(trade_date)
        # SQLite 全量 ticker 集合 — 已迁移的 ticker 以 SQLite 为权威, 无需回退
        # parquet (5ms/文件 × 5800 个未覆盖 ticker ≈ 29s 的坑, 2026-08-14 修复)
        sqlite_tickers = set(store.tickers())
        covered = 0
        total = 0
        for path in daily_dir.glob("*.parquet"):
            total += 1
            ticker = path.stem.replace("_", ".")
            if not ticker:
                continue
            if ticker in covering:
                covered += 1
            elif ticker not in sqlite_tickers:
                # SQLite 未迁此 ticker → parquet 是唯一来源, 读 parquet 判断
                if _daily_file_covers(path, trade_date):
                    covered += 1
    except OSError:
        return CacheCheck(
            "daily_manifest",
            "候选逐票日线",
            "missing",
            True,
            path=str(daily_dir),
            detail="daily 目录读取失败",
        )
    if covered >= min_daily_files:
        status = "ok"
    elif covered:
        status = "warn"
    else:
        status = "missing"
    return CacheCheck(
        "daily_manifest",
        "候选逐票日线",
        status,
        True,
        count=covered,
        path=str(daily_dir),
        detail=f"{covered}/{total} 个日线缓存覆盖 {trade_date}，目标至少 {min_daily_files} 个",
    )


def _etf_daily_check(cache_dir: Path, trade_date: str) -> CacheCheck:
    """ETF 日线 (etf/daily/*.parquet) 覆盖目标日的数量 (Analysis 动量注入用).

    optional: Analysis 的 tier2 动量缺失时有 get_daily_bars 工具兜底 + 显式
    缺失标记, 不阻断圆桌 (2026-08-12 P1-2 新增)。
    """
    from .build_cache import _daily_file_covers

    etf_dir = cache_dir / "etf" / "daily"
    if not etf_dir.exists():
        return CacheCheck(
            "etf_daily",
            "ETF 日线",
            "missing",
            False,
            path=str(etf_dir),
            detail="etf/daily 目录不存在",
        )
    covered = 0
    total = 0
    try:
        for path in etf_dir.glob("*.parquet"):
            total += 1
            if _daily_file_covers(path, trade_date):
                covered += 1
    except OSError:
        return CacheCheck(
            "etf_daily",
            "ETF 日线",
            "missing",
            False,
            path=str(etf_dir),
            detail="etf/daily 目录读取失败",
        )
    status = "ok" if covered else "warn"
    return CacheCheck(
        "etf_daily",
        "ETF 日线",
        status,
        False,
        count=covered,
        path=str(etf_dir),
        detail=f"{covered}/{total} 个 ETF 日线覆盖 {trade_date}",
    )


def _json_count(path: Path) -> int:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return 0
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for key in ("stocks", "items", "records", "data"):
            value = data.get(key)
            if isinstance(value, list):
                return len(value)
        return len(data)
    return 0


def _remediation(trade_date: str, checks: list[CacheCheck]) -> list[dict[str, str]]:
    missing_required = [
        item for item in checks if item.required and item.status == "missing"
    ]
    warn_required = [item for item in checks if item.required and item.status == "warn"]
    if missing_required:
        names = "、".join(item.label for item in missing_required[:4])
        return [
            {
                "level": "err",
                "title": "先补齐必需本地缓存",
                "detail": f"{names} 缺失；建议运行 build-cache --date {trade_date} 后再启动市场热点圆桌。",
            }
        ]
    if warn_required:
        names = "、".join(item.label for item in warn_required[:4])
        return [
            {
                "level": "warn",
                "title": "缓存可用但覆盖偏弱",
                "detail": f"{names} 覆盖不足；正式分析前建议刷新对应缓存。",
            }
        ]
    optional_missing = [
        item for item in checks if not item.required and item.status == "missing"
    ]
    if optional_missing:
        names = "、".join(item.label for item in optional_missing[:4])
        return [
            {
                "level": "warn",
                "title": "可选缓存未完全就绪",
                "detail": f"{names} 缺失；系统可继续，但新闻/短线解释力会下降。",
            }
        ]
    return [
        {
            "level": "ok",
            "title": "本地缓存已就绪",
            "detail": "市场热点扫描所需必需缓存均可用。",
        }
    ]
