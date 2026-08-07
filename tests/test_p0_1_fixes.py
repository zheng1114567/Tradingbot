"""P0-1 阻塞修复的回归测试 (F2/F3 的验收证据, F1 已随 backtest_agent 删除).

- F2: ``test_web_path_uses_analyze_multi_agent`` — Web 路径必须调到
  ``TradingSystem.analyze(use_multi_agent=True)`` (== analyze_multi_agent),
  不能再调旧的 ``system.workflow.stream()``。
  (DEPRECATED ADR-0017: TradingSystem 整个删除时此测试同步移除, 留给 PR-E.)
- F3: ``test_api_key_does_not_leak_to_os_environ`` — web 端 per-request
  api_key 走 thread-local 隔离, 不会污染 os.environ, 也不会被其他
  工作线程读到。
"""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from advanced_trading_agent.llm import client as llm_client_module


# ============================================================
# F1 — Backtest sample_size 聚合
def test_api_key_does_not_leak_to_os_environ(monkeypatch):
    """F3: ``_apply_llm_overrides`` 不能写 os.environ; 多 worker 并发
    时, 一个 thread 改 api_key 不影响另一个 thread。
    """
    from advanced_trading_agent.llm.client import (
        set_thread_api_key,
        clear_thread_api_key,
        require_llm_api_key,
    )
    from advanced_trading_agent.llm import provider_registry

    sentinel_env = "P0_TEST_SENTINEL_KEY"
    # 提前 delenv, 确保 baseline 干净
    monkeypatch.delenv(sentinel_env, raising=False)
    monkeypatch.setattr(llm_client_module, "_llm_disabled", lambda: True)

    # 注册一个临时 provider 以便单测不污染生产 spec
    sentinel_spec = provider_registry.ProviderSpec(
        provider="p0test",
        api_key_envs=(sentinel_env,),
        base_url="",
        base_url_envs=(),
        default_model="p0test-model",
    )
    monkeypatch.setitem(provider_registry.PROVIDER_SPECS, "p0test", sentinel_spec)

    snapshot: dict[str, list[str | None]] = {
        "thread_a": [],
        "thread_b": [],
        "os_during_a": [],
        "os_during_b": [],
    }
    barrier = threading.Barrier(2)
    errors: list[str] = []

    def _worker(thread_name: str, key_value: str) -> None:
        try:
            set_thread_api_key(sentinel_env, key_value)
            # 关键: 在整个并发窗口里, sentinel_env **绝不能** 出现在 os.environ
            snapshot[f"os_during_{thread_name.lower()[-1]}"].append(
                os.environ.get(sentinel_env)
            )
            barrier.wait(timeout=5)
            # 读自己 thread 写进去的 key, 必须等于 key_value
            api_key, _env = require_llm_api_key("p0test")
            snapshot[thread_name].append(api_key)
            # 再次采样 os.environ, 验证依然没写入
            snapshot[f"os_during_{thread_name.lower()[-1]}"].append(
                os.environ.get(sentinel_env)
            )
        except Exception as exc:  # pragma: no cover - diagnostic
            errors.append(f"{thread_name}: {exc!r}")
        finally:
            clear_thread_api_key(sentinel_env)

    with ThreadPoolExecutor(max_workers=2) as ex:
        f_a = ex.submit(_worker, "thread_a", "key-A-12345")
        f_b = ex.submit(_worker, "thread_b", "key-B-67890")
        f_a.result(timeout=5)
        f_b.result(timeout=5)

    assert not errors, f"并发 worker 异常: {errors}"
    # A 看到 key-A, B 看到 key-B (不交叉)
    assert snapshot["thread_a"] == ["key-A-12345"], snapshot
    assert snapshot["thread_b"] == ["key-B-67890"], snapshot
    # 整个过程 os.environ 都没写入 sentinel_env
    for slot in ("os_during_a", "os_during_b"):
        for sample in snapshot[slot]:
            assert sample is None, (
                f"thread-local 写入泄漏到 os.environ: {slot} -> {sample!r}"
            )

    # 直接验证 _apply_llm_overrides 也不写 os.environ
    from advanced_trading_agent.web.console import _apply_llm_overrides

    restore = _apply_llm_overrides(
        provider="p0test", model="p0test-model", api_key="sentinel-XYZ-001"
    )
    try:
        assert os.environ.get(sentinel_env) is None, (
            "_apply_llm_overrides 仍然写入了 os.environ — F3 未生效"
        )
        api_key, _env = require_llm_api_key("p0test")
        assert api_key == "sentinel-XYZ-001"
    finally:
        restore()
        clear_thread_api_key(sentinel_env)

    # restore 之后必须能回到 baseline (无 key)
    with pytest.raises(llm_client_module.MissingAPIKeyError):
        require_llm_api_key("p0test")


def test_apply_llm_overrides_no_os_environ_writes(monkeypatch):
    """F3 补充: ``_apply_llm_overrides`` 的 finally 路径也不写 os.environ。

    旧实现里 finally 会调 os.environ[saved["_env_key"]] = saved["_env_val"],
    F3 改造后应该完全没有 os.environ 写入。
    """
    from advanced_trading_agent.llm import provider_registry

    sentinel_env = "P0TEST_API_KEY_2"
    sentinel_spec = provider_registry.ProviderSpec(
        provider="p0test2",
        api_key_envs=(sentinel_env,),
        base_url="",
        base_url_envs=(),
        default_model="p0test-model",
    )
    monkeypatch.setitem(provider_registry.PROVIDER_SPECS, "p0test2", sentinel_spec)

    writes: list[tuple[str, str]] = []
    deletes: list[str] = []

    real_setitem = os.environ.__setitem__
    real_delitem = os.environ.__delitem__

    def _spy_setitem(key, value):
        writes.append((key, value))
        real_setitem(key, value)

    def _spy_delitem(key):
        deletes.append(key)
        try:
            real_delitem(key)
        except KeyError:
            pass

    monkeypatch.setattr(os.environ, "__setitem__", _spy_setitem)
    monkeypatch.setattr(os.environ, "__delitem__", _spy_delitem)

    from advanced_trading_agent.web.console import _apply_llm_overrides
    from advanced_trading_agent.llm.client import clear_thread_api_key

    restore = _apply_llm_overrides(
        provider="p0test2", model="p0test-model", api_key="P0TEST_KEY"
    )
    try:
        # 写 api_key 期间不能写 os.environ
        api_writes = [k for (k, _) in writes if "P0TEST" in k or "API_KEY" in k]
        assert not api_writes, f"_apply_llm_overrides 期间仍写 os.environ: {api_writes}"
    finally:
        restore()
        clear_thread_api_key("P0TEST_API_KEY")

    # restore 之后也不能写 os.environ
    post_writes = [k for (k, _) in writes if "P0TEST" in k or "API_KEY" in k]
    post_deletes = [k for k in deletes if "P0TEST" in k or "API_KEY" in k]
    assert not post_writes, f"restore 之后写入 os.environ: {post_writes}"
    assert not post_deletes, f"restore 之后删除 os.environ: {post_deletes}"
