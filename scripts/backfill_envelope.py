"""一次性补老缓存 envelope 元数据（ADR-0030 / ADR-0031 / Sprint 0 T5）。

行为:
- 遍历 ``data/results/local_cache``（以及 ``data/cache``）下 *.json 文件。
- 已带 ``.meta.json`` sidecar 的文件 → 跳过（幂等）。
- 否则：
  - 加 ``envelope_version="legacy"`` / ``raw_hash=""`` / ``ingested_at=mtime`` /
    ``legacy_unknown=true``。
  - 文件名匹配 ``northbound_top10_*`` 且内容 ``_source="dragon_tiger"`` →
    改名为 ``*_proxy_*.json`` + 写 ``is_proxy=True`` /
    ``proxy_reason="dragon_tiger_proxy_for_northbound"``。
- 支持 ``--dry-run``：打印将做的改动，不实际写盘。

回滚: 移除 ``.meta.json`` 与改名后的 ``*_proxy_*`` 文件即可；原文件不会被破坏（改名走 shutil.move）。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEGACY_VERSION = "legacy"
PROXY_REASON_NB = "dragon_tiger_proxy_for_northbound"
NORTHBOUND_PATTERN = "northbound_top10_"


def _default_cache_roots() -> list[Path]:
    """两个缓存根目录并存：results/local_cache 与 data/cache。"""
    roots = []
    for rel in ("data/results/local_cache", "data/cache"):
        p = ROOT / rel
        if p.exists():
            roots.append(p)
    return roots


def _is_already_enveloped(path: Path) -> bool:
    """已带 sidecar → 跳过。"""
    return path.with_suffix(path.suffix + ".meta.json").exists()


def _should_proxy_rename(payload: object, filename: str) -> tuple[bool, str]:
    """判定是否需要把文件标记为 proxy。"""
    name = filename.lower()
    if name.startswith(NORTHBOUND_PATTERN):
        if isinstance(payload, list):
            if any(isinstance(it, dict) and str(it.get("_source", "")) == "dragon_tiger" for it in payload):
                return True, PROXY_REASON_NB
    return False, ""


def backfill_one(path: Path, *, dry_run: bool) -> dict[str, str]:
    """处理单个 json 文件，返回 action summary。"""
    if _is_already_enveloped(path):
        return {"path": str(path), "action": "skip_enveloped"}

    try:
        with path.open("r", encoding="utf-8") as f:
            payload = json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return {"path": str(path), "action": "skip_invalid", "reason": str(exc)}

    target = path
    is_proxy, proxy_reason = _should_proxy_rename(payload, path.name)
    if is_proxy:
        # northbound_top10_2026-08-10.json → northbound_top10_2026-08-10_proxy.json
        suffix = path.suffix  # .json
        stem = path.name[: -len(suffix)] if suffix else path.name
        target = path.with_name(f"{stem}_proxy{suffix}")

    action = "rename+envelope" if is_proxy else "envelope_only"

    meta = {
        "envelope_version": LEGACY_VERSION,
        "method": "legacy_unknown",
        "source": "local_cache",
        "source_endpoint": f"local://{path}" if not str(path).startswith(str(ROOT)) else f"local://{path.relative_to(ROOT)}",
        "upstream_family": "local_cache",
        "as_of_date": "",
        "available_at": None,
        "event_time": None,
        "ingested_at": datetime.fromtimestamp(path.stat().st_mtime).isoformat(),
        "vendor_version": None,
        "is_proxy": is_proxy,
        "proxy_reason": proxy_reason,
        "raw_hash": "",
        "record_count": len(payload) if isinstance(payload, list) else None,
        "legacy_unknown": True,
    }

    if not dry_run:
        if target != path:
            shutil.move(str(path), str(target))
        meta_path = target.with_suffix(target.suffix + ".meta.json")
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    return {"path": str(target), "action": action, "is_proxy": str(is_proxy)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill envelope metadata for legacy cache files.")
    parser.add_argument("--roots", nargs="*", default=None, help="Cache roots (default: data/results/local_cache, data/cache).")
    parser.add_argument("--dry-run", action="store_true", help="Print actions only, no file mutation.")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of files processed.")
    args = parser.parse_args(argv)

    roots = [Path(r) for r in args.roots] if args.roots else _default_cache_roots()
    if not roots:
        print("No cache roots found.", file=sys.stderr)
        return 1

    actions = []
    count = 0
    for root in roots:
        for path in sorted(root.rglob("*.json")):
            if path.name.endswith(".meta.json"):
                continue
            if args.limit is not None and count >= args.limit:
                break
            actions.append(backfill_one(path, dry_run=args.dry_run))
            count += 1

    # 汇总
    by_action: dict[str, int] = {}
    for a in actions:
        by_action[a["action"]] = by_action.get(a["action"], 0) + 1
    print(json.dumps({"roots": [str(r) for r in roots], "dry_run": args.dry_run,
                       "total": len(actions), "by_action": by_action}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())