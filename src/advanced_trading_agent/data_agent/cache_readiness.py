"""Local cache readiness checks for market-hotspot analysis.

The checks in this module are intentionally read-only. They inspect local cache
files and the daily cache manifest so the UI can warn about missing data before
starting a vendor/LLM-backed analysis run.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import config
from .cache_manifest import manifest_lock
from .trading_calendar import resolve_market_trade_date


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
    """Return a local-only readiness snapshot for market-wide hotspot scans."""
    td = resolve_market_trade_date(trade_date)
    cache_dir = Path(output_dir or config.get("results_dir")) / "local_cache"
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
    return {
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


def _file_check(id_: str, label: str, path: Path, *, required: bool) -> CacheCheck:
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
    manifest_path = cache_dir / "cache_manifest.json"
    if not manifest_path.exists():
        return CacheCheck(
            "daily_manifest",
            "候选逐票日线",
            "missing",
            True,
            path=str(manifest_path),
            detail="cache_manifest.json 不存在",
        )
    try:
        with manifest_lock:
            payload = json.loads(manifest_path.read_text("utf-8"))
    except (json.JSONDecodeError, OSError):
        # OSError: 读取与并发 os.replace 竞争时可能短暂 PermissionError,
        # 按"无法解析"处理 (与 CacheManifest._load 一致), 不扩散异常。
        return CacheCheck(
            "daily_manifest",
            "候选逐票日线",
            "missing",
            True,
            path=str(manifest_path),
            detail="cache_manifest.json 无法解析",
        )

    entries = payload.get("entries", {}) if isinstance(payload, dict) else {}
    covered = 0
    total = 0
    if isinstance(entries, dict):
        for raw in entries.values():
            if not isinstance(raw, dict) or raw.get("kind") != "daily":
                continue
            total += 1
            if _entry_covers_trade_date(raw, trade_date, cache_dir):
                covered += 1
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
        path=str(manifest_path),
        detail=f"{covered}/{total} 个日线缓存覆盖 {trade_date}，目标至少 {min_daily_files} 个",
    )


def _entry_covers_trade_date(
    entry: dict[str, Any],
    trade_date: str,
    cache_dir: Path,
) -> bool:
    start = str(entry.get("start_date") or "")
    end = str(entry.get("end_date") or "")
    if start and end and start <= trade_date <= end:
        raw_path = str(entry.get("path") or "")
        if not raw_path:
            return False
        path = _resolve_manifest_path(raw_path, cache_dir)
        return path.exists()
    return False


def _resolve_manifest_path(raw_path: str, cache_dir: Path) -> Path:
    path = Path(raw_path)
    if path.is_absolute():
        return path

    normalized = Path(raw_path.replace("\\", "/"))
    candidates = [path]
    if normalized != path:
        candidates.append(normalized)
    candidates.extend([cache_dir / path, cache_dir / normalized])
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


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
