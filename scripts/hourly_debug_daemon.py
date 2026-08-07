from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
STATE_DIR = ROOT / ".tmp" / "hourly_debug_daemon"
PID_FILE = STATE_DIR / "hourly_debug.pid.json"
OUT_LOG = STATE_DIR / "hourly_debug.out.log"
ERR_LOG = STATE_DIR / "hourly_debug.err.log"


def build_child_env() -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(SRC) + (os.pathsep + existing if existing else "")
    return env


def build_hourly_debug_command(args: argparse.Namespace) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "advanced_trading_agent.data_agent.hourly_debug",
        "--interval-seconds",
        str(args.interval_seconds),
        "--scan-top-n",
        str(args.scan_top_n),
    ]
    if args.trade_date:
        command.extend(["--date", args.trade_date])
    if args.output_dir:
        command.extend(["--output-dir", args.output_dir])
    if args.no_pull:
        command.append("--no-pull")
    if args.cache_only:
        command.append("--cache-only")
    if args.no_require_news_cache:
        command.append("--no-require-news-cache")
    return command


def process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def load_pid_state() -> dict[str, Any] | None:
    if not PID_FILE.exists():
        return None
    try:
        return json.loads(PID_FILE.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def current_status() -> dict[str, Any]:
    state = load_pid_state() or {}
    pid = int(state.get("pid") or 0)
    alive = process_alive(pid)
    return {
        "running": alive,
        "pid": pid if alive else None,
        "state_file": str(PID_FILE),
        "stdout_log": str(OUT_LOG),
        "stderr_log": str(ERR_LOG),
        "started_at": state.get("started_at", ""),
        "command": state.get("command", []),
    }


def start_daemon(args: argparse.Namespace) -> dict[str, Any]:
    status = current_status()
    if status["running"]:
        status["message"] = "hourly-debug daemon already running"
        return status

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    command = build_hourly_debug_command(args)
    stdout = OUT_LOG.open("ab", buffering=0)
    stderr = ERR_LOG.open("ab", buffering=0)
    popen_kwargs: dict[str, Any] = {
        "cwd": str(ROOT),
        "env": build_child_env(),
        "stdin": subprocess.DEVNULL,
        "stdout": stdout,
        "stderr": stderr,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        ) | getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(command, **popen_kwargs)
    state = {
        "pid": proc.pid,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "command": command,
        "stdout_log": str(OUT_LOG),
        "stderr_log": str(ERR_LOG),
    }
    PID_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), "utf-8")
    return {
        "running": True,
        "pid": proc.pid,
        "message": "hourly-debug daemon started",
        **state,
    }


def stop_daemon() -> dict[str, Any]:
    state = load_pid_state() or {}
    pid = int(state.get("pid") or 0)
    if not process_alive(pid):
        return {
            "running": False,
            "pid": None,
            "message": "hourly-debug daemon is not running",
        }
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            check=False,
            capture_output=True,
            text=True,
        )
    else:
        os.kill(pid, signal.SIGTERM)
    return {
        "running": False,
        "pid": pid,
        "message": "hourly-debug daemon stop requested",
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Start/status/stop the hourly-debug background loop."
    )
    sub = parser.add_subparsers(dest="action", required=True)

    start = sub.add_parser("start", help="Start hourly-debug as a background process")
    start.add_argument(
        "--date",
        dest="trade_date",
        help="Trade date YYYY-MM-DD; omit to resolve each pass",
    )
    start.add_argument(
        "--output-dir", help="Results/cache root; default uses configured results_dir"
    )
    start.add_argument("--interval-seconds", type=int, default=3600)
    start.add_argument("--scan-top-n", type=int, default=8)
    start.add_argument(
        "--no-pull", action="store_true", help="Do not refresh missing local cache"
    )
    start.add_argument(
        "--cache-only",
        action="store_true",
        help="Disable live vendor fallback during scan",
    )
    start.add_argument(
        "--no-require-news-cache",
        action="store_true",
        help="Do not treat missing same-day ticker/sector news cache as a refresh trigger",
    )

    sub.add_parser("status", help="Show daemon status")
    sub.add_parser("stop", help="Stop daemon if running")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.action == "start":
        payload = start_daemon(args)
    elif args.action == "status":
        payload = current_status()
    elif args.action == "stop":
        payload = stop_daemon()
    else:  # pragma: no cover - argparse prevents this
        raise ValueError(args.action)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
