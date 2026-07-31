#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pre-flight config check — 启动 web / 跑 e2e 之前先用这个验一遍。

解决的问题:
  * ATA_LLM_PROVIDER 选了 qwen, 但只设了 DEEPSEEK_API_KEY (一调 LLM 就 'no apikey')
  * 别的常见配错: provider 拼错、key 留空、key 写成 placeholder

用法 (PowerShell / bash 都行):
  python scripts/preflight_check.py            # 默认检查
  python scripts/preflight_check.py --check-llm  # 多花点时间真调一次 LLM 验证 key 可用
  python scripts/preflight_check.py --strict  # WARN 也算失败 (CI 用)

退出码: 0 = 通过, 1 = 有 ERROR, 2 = --strict 下有 WARN。
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

# 让脚本不依赖包安装也能 import —— 把 src 加进 sys.path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

from advanced_trading_agent.llm.provider_registry import (  # noqa: E402
    PROVIDER_SPECS,
    first_env_value,
    provider_spec,
    valid_providers,
)


# ANSI 颜色, 跨平台 (Windows 10+ 终端都支持)
class _C:
    RED = "\033[31m"
    YELLOW = "\033[33m"
    GREEN = "\033[32m"
    DIM = "\033[2m"
    BOLD = "\033[1m"
    RESET = "\033[0m"


_USE_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def _paint(s: str, color: str) -> str:
    if not _USE_COLOR:
        return s
    return f"{color}{s}{_C.RESET}"


# ── 关键 key 形态的轻校验 (不验证有效性, 只抓明显写错) ──
_KEY_SHAPES: dict[str, re.Pattern[str]] = {
    # DeepSeek / OpenAI 风格: sk- 前缀
    "deepseek": re.compile(r"^sk-[A-Za-z0-9]{16,}$"),
    "openai": re.compile(r"^sk-(?:proj-)?[A-Za-z0-9]{16,}$"),
    # 阿里云 DashScope: sk- 前缀但通常 32+ 字符
    "qwen": re.compile(r"^sk-[A-Za-z0-9]{16,}$"),
    # Moonshot: sk- 前缀
    "kimi": re.compile(r"^sk-[A-Za-z0-9]{16,}$"),
    # 智谱: 24 字符 hex
    "glm": re.compile(r"^[A-Za-z0-9]{16,}\.[A-Za-z0-9]{8,}$"),
    # Anthropic: sk-ant- 前缀
    "anthropic": re.compile(r"^sk-ant-[A-Za-z0-9_\-]{16,}$"),
}


def _looks_like_placeholder(value: str) -> bool:
    """抓 'your_key_here' / 'changeme' / '<...>' 之类的占位符。"""
    if not value:
        return True
    lowered = value.strip().lower()
    placeholders = {
        "your_key_here",
        "your-key-here",
        "changeme",
        "todo",
        "todo_replace",
        "replace_me",
        "your_api_key",
        "sk-xxxxxxxx",
        "sk-...",
    }
    if lowered in placeholders:
        return True
    if lowered.startswith("your_") or lowered.startswith("my_"):
        return True
    if lowered.startswith("<") and lowered.endswith(">"):
        return True
    return False


def _load_env() -> Path | None:
    """加载 .env, 返回 .env 路径 (找不到返回 None)。

    查找顺序 (第一个存在的为准):
      1. CWD/.env  — 用户在自己工作目录跑时优先
      2. 脚本所在项目根/.env  — 兜底, 适配 cwd 不可控的场景 (systemd / IDE 等)
    """
    candidates = [Path.cwd() / ".env", _PROJECT_ROOT / ".env"]
    for env_path in candidates:
        if env_path.exists():
            # override=False 让已有的环境变量优先 (CI 注入 key 的常见做法)
            load_dotenv(env_path, override=False)
            return env_path
    return None


# ── 单项检查, 返回 (level, message) ──
def check_provider() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    provider = os.environ.get("ATA_LLM_PROVIDER", "").strip().lower()
    if not provider:
        out.append(("ERROR", "ATA_LLM_PROVIDER 未设置"))
    elif provider not in valid_providers():
        valid_list = ", ".join(sorted(valid_providers()))
        out.append(
            (
                "ERROR",
                f"ATA_LLM_PROVIDER={provider!r} 不在白名单, 可选: {valid_list}",
            )
        )
    else:
        spec = provider_spec(provider)
        out.append(
            (
                "OK",
                f"  ATA_LLM_PROVIDER = {provider} (default model: {spec.default_model})",
            )
        )
    return out


def check_api_key(provider: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if not provider or provider not in PROVIDER_SPECS:
        return out
    spec = provider_spec(provider)
    key_value, key_label = first_env_value(spec.api_key_envs)
    if not key_value:
        envs = " / ".join(spec.api_key_envs)
        out.append(
            (
                "ERROR",
                f"provider={provider} 需要 {envs}, 但 .env / 进程环境里都没找到",
            )
        )
        return out
    if _looks_like_placeholder(key_value):
        out.append(
            (
                "ERROR",
                f"{key_label} 还是占位符 ({key_value!r}), 请填入真 key",
            )
        )
        return out
    masked = key_value[:6] + "..." + key_value[-4:] if len(key_value) > 12 else "***"
    out.append(("OK", f"  {key_label} = {masked}"))
    # 形态校验 (宽松, 仅供参考)
    shape = _KEY_SHAPES.get(provider)
    if shape and not shape.match(key_value):
        out.append(
            (
                "WARN",
                f"  {key_label} 形态不像 {provider} 的标准 key, 检查一下有没有多空格 / 少字符",
            )
        )
    return out


def check_model() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    model = os.environ.get("ATA_LLM_MODEL", "").strip()
    if model:
        out.append(("OK", f"  ATA_LLM_MODEL = {model}"))
    else:
        provider = os.environ.get("ATA_LLM_PROVIDER", "").strip().lower() or "qwen"
        spec = provider_spec(provider)
        out.append(
            (
                "WARN",
                f"ATA_LLM_MODEL 未设置, 会用 provider 的 default_model ({spec.default_model})",
            )
        )
    return out


def check_auth_token() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if not os.environ.get("ATA_WEB_AUTH_TOKEN"):
        out.append(
            (
                "WARN",
                "ATA_WEB_AUTH_TOKEN 未设置 — web console 仅本机可访问, "
                "生产 / 远程访问前必设",
            )
        )
    return out


def check_data_dirs() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for env_key in ("ATA_DATA_CACHE_DIR", "ATA_RESULTS_DIR"):
        path_str = os.environ.get(env_key, "").strip()
        if not path_str:
            continue
        p = Path(path_str).expanduser()
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            out.append(
                (
                    "ERROR",
                    f"{env_key}={path_str!r} 无法创建: {exc}",
                )
            )
            continue
        out.append(("OK", f"  {env_key} = {p} (可写)"))
    return out


def check_llm_live(provider: str) -> list[tuple[str, str]]:
    """真调一次 LLM 验证 key 有效, 比较慢 (默认不跑)。"""
    out: list[tuple[str, str]] = []
    if not provider or provider not in PROVIDER_SPECS:
        return out
    try:
        from advanced_trading_agent.llm.client import LLMClient
    except Exception as exc:  # pragma: no cover
        out.append(("ERROR", f"无法 import LLMClient: {exc}"))
        return out
    try:
        client = LLMClient(
            provider=provider, model=os.environ.get("ATA_LLM_MODEL") or None
        )
        reply = client.chat([{"role": "user", "content": "ping"}], max_tokens=8)
        out.append(
            ("OK", f"  LLM 调通 (provider={provider}, 收到 {len(str(reply))} 字符)")
        )
    except Exception as exc:
        out.append(("ERROR", f"LLM 调用失败: {type(exc).__name__}: {exc}"))
    return out


# ── 报告 ──
def _format_issues(issues: list[tuple[str, str]]) -> None:
    for level, msg in issues:
        if level == "OK":
            print(_paint(f"  ✓ {msg}", _C.GREEN))
        elif level == "WARN":
            print(_paint(f"  ⚠ {msg}", _C.YELLOW))
        else:
            print(_paint(f"  ✗ {msg}", _C.RED))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--check-llm", action="store_true", help="多花点时间真调一次 LLM 验证 key"
    )
    p.add_argument("--strict", action="store_true", help="WARN 也算失败 (CI 用)")
    p.add_argument("--no-color", action="store_true", help="强制无颜色 (CI / log 友好)")
    args = p.parse_args(argv)

    global _USE_COLOR
    if args.no_color or os.environ.get("NO_COLOR"):
        _USE_COLOR = False

    print(_paint("→ Pre-flight check", _C.BOLD))

    env_path = _load_env()
    if env_path:
        print(_paint(f"  .env  = {env_path}", _C.DIM))
    else:
        print(_paint("  .env  = (未找到, 全部走进程环境)", _C.DIM))

    provider = os.environ.get("ATA_LLM_PROVIDER", "").strip().lower()
    sections: list[tuple[str, list[tuple[str, str]]]] = [
        ("[1] LLM provider", check_provider()),
        (f"[2] API key (provider={provider or '?'})", check_api_key(provider)),
        ("[3] Model", check_model()),
        ("[4] Auth token", check_auth_token()),
        ("[5] Data dirs", check_data_dirs()),
    ]
    if args.check_llm and provider and provider in PROVIDER_SPECS:
        sections.append(
            (f"[6] LLM live ping (provider={provider})", check_llm_live(provider))
        )

    error_count = 0
    warn_count = 0
    for title, issues in sections:
        print()
        print(_paint(title, _C.BOLD))
        if not issues:
            print(_paint("  (无检查项)", _C.DIM))
            continue
        _format_issues(issues)
        error_count += sum(1 for lvl, _ in issues if lvl == "ERROR")
        warn_count += sum(1 for lvl, _ in issues if lvl == "WARN")

    print()
    print(_paint("─" * 60, _C.DIM))
    if error_count:
        print(_paint(f"  ✗ {error_count} errors, {warn_count} warnings", _C.RED))
        return 1
    if warn_count and args.strict:
        print(_paint(f"  ✗ (--strict) {warn_count} warnings", _C.RED))
        return 2
    if warn_count:
        print(_paint(f"  ✓ {warn_count} warnings (非阻塞)", _C.YELLOW))
    else:
        print(_paint("  ✓ all checks passed", _C.GREEN))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
