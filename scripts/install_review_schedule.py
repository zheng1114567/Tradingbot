"""Install the delayed-reflection review as a scheduled job.

This is the **standalone** path. The same effect is also available
automatically: any analysis command (`--sector-etf-analyze`, `analyze_single`,
etc.) triggers the cheap auto-review at the end if there are pending
decisions in the memory store. This script is for users who want the review
to run on a wall-clock schedule independent of analysis runs.

Usage
-----
    python scripts/install_review_schedule.py --print         # 打印安装命令
    python scripts/install_review_schedule.py --print --time 16:30
    python scripts/install_review_schedule.py --install       # 自动安装（Linux/macOS）
    python scripts/install_review_schedule.py --time "16:30" --price-file data/cache/prices.csv

What it does
------------
Prints (and optionally installs) a scheduled job that runs every weekday at
the chosen local time::

    python -m advanced_trading_agent.main --run-review [--date YYYY-MM-DD] [--price-file PATH]

The ``--run-review`` flag is the dedicated entry point: it only triggers the
review pass, performs no LLM/data work, and is safe to run from a cron.

Why "weekday 16:30 local" by default
------------------------------------
A-share market closes at 15:00; by 16:30 the post-close price files are
usually available from free sources. Run the review then to resolve any
pending decisions from the day.

Notes
-----
* On Linux/macOS, ``--install`` appends a crontab entry under a
  ``# advanced_trading_agent:review`` marker so it can be uninstalled
  cleanly with ``--uninstall``.
* On Windows, the script does **not** touch the Task Scheduler automatically
  (Windows ACLs vary). It prints a ready-to-paste ``schtasks`` command
  instead.
* The script never auto-installs without an explicit ``--install`` flag.
"""

from __future__ import annotations

import argparse
import platform
import subprocess
import sys
from datetime import datetime

# Marker so uninstall can find our line reliably.
CRON_MARKER = "# advanced_trading_agent:review"
WINDOWS_TASK_NAME = "AdvancedTradingAgentDailyReview"

DEFAULT_TIME = "16:30"
DEFAULT_PRICE_FILE = ""  # empty → run without resolving outcomes (summary only)


def _build_python_invocation(args: argparse.Namespace) -> list[str]:
    """Return the argv that the scheduled job should run."""
    parts: list[str] = [
        sys.executable,
        "-m",
        "advanced_trading_agent.main",
        "--run-review",
    ]
    if args.date:
        parts += ["--date", args.date]
    if args.price_file:
        parts += ["--price-file", args.price_file]
    return parts


def _build_cron_line(args: argparse.Namespace) -> str:
    """Build a single crontab line."""
    hour, minute = args.time.split(":")
    # Cron weekday: 1-5 (Mon-Fri). A-share market is Mon-Fri only.
    invocation = " ".join(_build_python_invocation(args))
    return f"{minute} {hour} * * 1-5 {invocation} {CRON_MARKER}"


def _build_windows_schtasks(args: argparse.Namespace) -> str:
    """Build a Windows ``schtasks`` command for the user to run."""
    invocation = " ".join(
        f'"{p}"' if " " in p else p for p in _build_python_invocation(args)
    )
    return (
        f"schtasks /Create /SC WEEKLY /D MON,TUE,WED,THU,FRI "
        f'/TN "{WINDOWS_TASK_NAME}" /TR "{invocation}" /ST {args.time} /F'
    )


def cmd_print(args: argparse.Namespace) -> int:
    """Print the schedule snippet for the current platform."""
    invocation = " ".join(_build_python_invocation(args))
    print(f"# 调度命令: {' '.join(invocation)}")
    print()
    if platform.system().lower().startswith("win"):
        print("# Windows 计划任务（粘贴到管理员 PowerShell）:")
        print(_build_windows_schtasks(args))
    else:
        print("# Linux/macOS crontab 行（追加到 `crontab -e`）:")
        print(_build_cron_line(args))
    print()
    print("# 想立即试跑一次:")
    print(f"  {invocation}")
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    """Install the schedule. Linux/macOS only — Windows prints the snippet."""
    if platform.system().lower().startswith("win"):
        print("Windows: --install 不自动执行（ACL 太碎），改为打印 schtasks 命令:")
        print(_build_windows_schtasks(args))
        return 0

    line = _build_cron_line(args)
    try:
        current = subprocess.run(
            ["crontab", "-l"], capture_output=True, text=True, check=False
        ).stdout
    except FileNotFoundError:
        print(
            "crontab 命令不可用 — 当前系统没有 vixie-cron / cronie。", file=sys.stderr
        )
        return 1

    if CRON_MARKER in current and not args.force:
        print("已经装过了，重复 --install 需要 --force。", file=sys.stderr)
        return 0

    # Strip any prior lines we wrote, then append the new one.
    kept = [
        ln
        for ln in current.splitlines()
        if ln.strip() and not ln.startswith(CRON_MARKER)
    ]
    new_crontab = "\n".join(kept + [line, ""])
    proc = subprocess.run(
        ["crontab", "-"], input=new_crontab, text=True, check=False, capture_output=True
    )
    if proc.returncode != 0:
        print(f"写入 crontab 失败: {proc.stderr}", file=sys.stderr)
        return proc.returncode
    print(f"已安装 cron: {line}")
    print("卸载: python scripts/install_review_schedule.py --uninstall")
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Remove the schedule we previously installed."""
    if platform.system().lower().startswith("win"):
        proc = subprocess.run(
            [
                "schtasks",
                "/Delete",
                "/TN",
                WINDOWS_TASK_NAME,
                "/F",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            print(f"已删除 Windows 计划任务: {WINDOWS_TASK_NAME}")
        else:
            print(
                f"删除失败（可能本来就没装）: {proc.stderr.strip() or proc.stdout.strip()}",
                file=sys.stderr,
            )
        return proc.returncode

    try:
        current = subprocess.run(
            ["crontab", "-l"], capture_output=True, text=True, check=False
        ).stdout
    except FileNotFoundError:
        return 1
    kept = [ln for ln in current.splitlines() if not ln.startswith(CRON_MARKER)]
    new_crontab = "\n".join(kept + [""])
    proc = subprocess.run(
        ["crontab", "-"], input=new_crontab, text=True, check=False, capture_output=True
    )
    if proc.returncode != 0:
        print(f"写入 crontab 失败: {proc.stderr}", file=sys.stderr)
        return proc.returncode
    print("已卸载 cron 任务。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install/print the daily delayed-reflection review schedule."
    )
    parser.add_argument(
        "--time",
        default=DEFAULT_TIME,
        help=f"本地执行时间 HH:MM（默认 {DEFAULT_TIME}，对应收盘后）",
    )
    parser.add_argument(
        "--date",
        default="",
        help="传给 --run-review 的固定日期（默认空 = 当天/最近交易日）",
    )
    parser.add_argument(
        "--price-file",
        default=DEFAULT_PRICE_FILE,
        help="可选：用于真正 resolve 待定决策的行情 CSV 路径",
    )
    parser.add_argument(
        "--print",
        action="store_true",
        help="只打印安装命令（默认行为）",
    )
    parser.add_argument(
        "--install",
        action="store_true",
        help="自动安装到系统调度器（Linux/macOS: crontab；Windows: 仅打印）",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="卸载之前安装的调度任务",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="--install 已存在时强制覆盖",
    )
    args = parser.parse_args(argv)

    # 简单校验时间格式
    try:
        datetime.strptime(args.time, "%H:%M")
    except ValueError:
        parser.error(f"--time 格式应为 HH:MM，得到 {args.time!r}")

    if args.uninstall:
        return cmd_uninstall(args)
    if args.install:
        return cmd_install(args)
    return cmd_print(args)


if __name__ == "__main__":
    raise SystemExit(main())
