"""Outcome / reflection ad-hoc CLI — Sprint 1 / ADR-0039.

用法:
    python -m advanced_trading_agent.cli.outcome_jobs resolve
    python -m advanced_trading_agent.cli.outcome_jobs reflect
    python -m advanced_trading_agent.cli.outcome_jobs all
    ata-outcomes reflect  # 安装后

设计原则:
- 模块入口（不依赖 web 启动）；
- 子命令简单 argparse, 未知子命令 SystemExit 2；
- 复用 MemoryStore / DailyStore / reflection_writer。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

logger = logging.getLogger(__name__)


def _resolve_only(args, memory_store, daily_store):
    from ..agents.outcome_resolver import resolve_pending_outcomes

    summary = resolve_pending_outcomes(memory_store, daily_store=daily_store)
    print(json.dumps({
        "command": "resolve",
        "resolved": summary.resolved,
        "errors": summary.errors,
    }, ensure_ascii=False, indent=2))
    return 0 if not summary.errors else 1


def _reflect_only(args, memory_store, daily_store):
    from ..agents.reflection_writer import write_reflections

    summary = write_reflections(memory_store)
    print(json.dumps({
        "command": "reflect",
        "written": summary.written,
        "parse_failed": summary.parse_failed,
        "skipped_no_llm": summary.skipped_no_llm,
        "skipped_disabled": summary.skipped_disabled,
        "errors": summary.errors,
    }, ensure_ascii=False, indent=2))
    return 0


def _all(args, memory_store, daily_store):
    rc = _resolve_only(args, memory_store, daily_store)
    _reflect_only(args, memory_store, daily_store)
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ata-outcomes",
        description="Memory outcome / reflection batch jobs (ADR-0039).",
    )
    parser.add_argument("command", choices=["resolve", "reflect", "all"],
                          help="resolve: 结算 pending decisions; "
                                "reflect: 给 settled outcome 写 LLM lesson; "
                                "all: 两者都跑（默认）")
    parser.add_argument("--cache-dir", default=None,
                          help="DailyStore cache_dir (默认 config.results_dir/local_cache)")
    parser.add_argument("--memory-path", default=None,
                          help="memory JSONL 路径 (默认 config.memory_path)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

    # Lazy imports
    from ..agents.memory_agent import MemoryStore
    from ..data_agent.daily_store import DailyStore
    from ..config import config

    memory_path = args.memory_path
    if memory_path is None and hasattr(config, "get"):
        memory_path = config.get("memory_path")
    mem = MemoryStore(path=memory_path)
    if mem._path is None:
        print(json.dumps({"error": "memory_path not configured",
                            "memory_path": memory_path}, ensure_ascii=False), file=sys.stderr)
        return 2

    cache_dir = args.cache_dir
    if cache_dir is None and hasattr(config, "get"):
        cache_dir = (config.get("results_dir") or "") + "/local_cache"
    daily_store = DailyStore(cache_dir=cache_dir) if cache_dir else DailyStore()

    handlers = {"resolve": _resolve_only, "reflect": _reflect_only, "all": _all}
    return handlers[args.command](args, mem, daily_store)


if __name__ == "__main__":
    sys.exit(main())