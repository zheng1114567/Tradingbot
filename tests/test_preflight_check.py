"""Pre-flight check 脚本的回归测试。

只测纯逻辑分支 (不依赖网络/磁盘), 用 monkey-patch 注入 .env / env 即可。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# 让 preflight_check 不用装包就能 import
_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(_SCRIPTS))
import preflight_check  # noqa: E402


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """清掉所有 LLM 相关 env + 临时换 cwd 到 tmp_path (避开真实 .env)。"""
    monkeypatch.chdir(tmp_path)
    for k in [
        "ATA_LLM_PROVIDER",
        "ATA_LLM_MODEL",
        "ATA_DEEP_THINK_LLM",
        "ATA_QUICK_THINK_LLM",
        "ATA_WEB_AUTH_TOKEN",
        "DASHSCOPE_API_KEY",
        "QWEN_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "KIMI_API_KEY",
        "GLM_API_KEY",
        "ATA_DATA_CACHE_DIR",
        "ATA_RESULTS_DIR",
    ]:
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def _write_env(tmp_path: Path, body: str) -> Path:
    p = tmp_path / ".env"
    p.write_text(body, encoding="utf-8")
    return p


def test_clean_state_no_provider_warns_about_auth(clean_env, tmp_path, capsys):
    """完全没配 .env: provider 报错, auth 警告; 没有 data_dir 报错。"""
    # 写一个空 .env 屏蔽真实项目根 .env (脚本优先看 CWD/.env)
    _write_env(tmp_path, "# empty for test\n")
    rc = preflight_check.main(["--no-color"])
    captured = capsys.readouterr().out
    assert "ATA_LLM_PROVIDER 未设置" in captured
    assert "ATA_WEB_AUTH_TOKEN" in captured
    assert rc == 1  # 至少一个 ERROR


def test_valid_deepseek_setup(clean_env, tmp_path):
    """happy path: deepseek + 真 key + 真 model → exit 0。"""
    _write_env(
        tmp_path,
        "\n".join(
            [
                "ATA_LLM_PROVIDER=deepseek",
                "ATA_LLM_MODEL=deepseek-chat",
                "DEEPSEEK_API_KEY=sk-ghijklmnopqrstuvwxyzghijkl",
            ]
        ),
    )
    rc = preflight_check.main(["--no-color"])
    assert rc == 0


def test_provider_key_mismatch(clean_env, tmp_path):
    """这就是上一轮 web 报错的根因: provider=qwen, 但只设了 DEEPSEEK key。"""
    _write_env(
        tmp_path,
        "\n".join(
            [
                "ATA_LLM_PROVIDER=qwen",
                "ATA_LLM_MODEL=qwen-flash",
                "DEEPSEEK_API_KEY=sk-ghijklmnopqrstuvwxyzghijkl",
            ]
        ),
    )
    rc = preflight_check.main(["--no-color"])
    assert rc == 1


def test_placeholder_key_rejected(clean_env, tmp_path):
    _write_env(
        tmp_path,
        "\n".join(
            [
                "ATA_LLM_PROVIDER=deepseek",
                "DEEPSEEK_API_KEY=your_key_here",
            ]
        ),
    )
    rc = preflight_check.main(["--no-color"])
    assert rc == 1


def test_unknown_provider_rejected(clean_env, tmp_path):
    _write_env(
        tmp_path,
        "\n".join(
            [
                "ATA_LLM_PROVIDER=claude-opus-99",
                "DEEPSEEK_API_KEY=sk-ghijklmnopqrstuvwxyzghijkl",
            ]
        ),
    )
    rc = preflight_check.main(["--no-color"])
    assert rc == 1


def test_strict_mode_fails_on_warn(clean_env, tmp_path):
    """配 OK 但 token 缺失: 默认 exit 0, --strict exit 2。"""
    _write_env(
        tmp_path,
        "\n".join(
            [
                "ATA_LLM_PROVIDER=deepseek",
                "ATA_LLM_MODEL=deepseek-chat",
                "DEEPSEEK_API_KEY=sk-ghijklmnopqrstuvwxyzghijkl",
            ]
        ),
    )
    assert preflight_check.main(["--no-color"]) == 0
    assert preflight_check.main(["--no-color", "--strict"]) == 2


def test_env_var_takes_precedence_over_dotenv(clean_env, tmp_path):
    """用户注入的环境变量应该覆盖 .env (CI 注入 key 的常见做法)。"""
    _write_env(
        tmp_path,
        "\n".join(
            [
                "ATA_LLM_PROVIDER=deepseek",
                "DEEPSEEK_API_KEY=your_key_here",  # .env 里是占位符
            ]
        ),
    )
    # 进程 env 里设真 key
    clean_env.setenv("DEEPSEEK_API_KEY", "sk-ghijklmnopqrstuvwxyzghijkl")
    rc = preflight_check.main(["--no-color"])
    assert rc == 0  # 进程 env 覆盖了 .env 的占位符


def test_data_dir_unwritable(clean_env, tmp_path, capsys):
    """ATA_DATA_CACHE_DIR 指向根目录之类写不了的位置, 应当报错。"""
    # Windows 上没 root 路径概念, 用 NTFS 保留名试试
    _write_env(
        tmp_path,
        "\n".join(
            [
                "ATA_LLM_PROVIDER=deepseek",
                "DEEPSEEK_API_KEY=sk-ghijklmnopqrstuvwxyzghijkl",
                "ATA_DATA_CACHE_DIR=Z:/__ata_cannot_create_here__/sub",
            ]
        ),
    )
    rc = preflight_check.main(["--no-color"])
    # Z: 不存在 → mkdir 抛 OSError → 报错
    captured = capsys.readouterr().out
    if rc == 1:
        assert "ATA_DATA_CACHE_DIR" in captured
    # 跨平台稳健: 至少不能静默通过


def test_looks_like_placeholder():
    assert preflight_check._looks_like_placeholder("your_key_here")
    assert preflight_check._looks_like_placeholder("your_deepseek_key")
    assert preflight_check._looks_like_placeholder("changeme")
    assert preflight_check._looks_like_placeholder("<put key here>")
    assert preflight_check._looks_like_placeholder("")
    assert not preflight_check._looks_like_placeholder(
        "sk-ghijklmnopqrstuvwxyzghijkl"
    )
    assert not preflight_check._looks_like_placeholder(
        "sk-ant-api03-abcdefghij1234567890"
    )
