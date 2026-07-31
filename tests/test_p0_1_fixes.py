"""P0-1 阻塞修复的回归测试 (3 项 F1/F2/F3 的验收证据)

- F1: ``test_backtest_sample_size_aggregates_all_samples`` — backtest_samples
  含多条时, sample_size 必须是求和, 而非 1 (旧 fake 占位)。
- F2: ``test_web_path_uses_analyze_multi_agent`` — Web 路径必须调到
  ``TradingSystem.analyze(use_multi_agent=True)`` (== analyze_multi_agent),
  不能再调旧的 ``system.workflow.stream()``。
- F3: ``test_api_key_does_not_leak_to_os_environ`` — web 端 per-request
  api_key 走 thread-local 隔离, 不会污染 os.environ, 也不会被其他
  工作线程读到。
"""

from __future__ import annotations

import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

import advanced_trading_agent.web.console as console
from advanced_trading_agent.agents.backtest_agent import create_backtest_agent
from advanced_trading_agent.agents.schemas import (
    BacktestReport,
    Confidence,
    MarketReport,
)
from advanced_trading_agent.llm import client as llm_client_module


# ============================================================
# F1 — Backtest sample_size 聚合
# ============================================================


class _ZeroTools:
    """BacktestTools stub: 跑不出现实回测, 强制走 tier2_data 路径。"""

    def run_backtest(self, ticker, trade_date):  # noqa: ARG002
        # 即便返回 1 也不能让 backtest_agent 走这里: 下面的 test 用
        # backtest_samples 喂数据, 分支顺序会优先 tier2。
        return {"sample_size": 0, "error": "no real backtest in unit test"}


def test_backtest_sample_size_aggregates_all_samples(base_state):
    """F1: 多个 backtest sample 必须求和, 不能再返回 1 (旧 fake 占位)。

    旧实现只取 ``backtest_samples[0]`` (5), 把它当最终 sample_size。
    新实现把 5 + 20 + 10 = 35 求和, 并按加权算 win_rate / avg_excess。
    """
    base_state["tier2_data"] = {
        "backtest_samples": [
            {
                "sample_size": 5,
                "win_rate": 0.4,
                "avg_excess_return": -0.01,
                "best_holding_period": 3,
            },
            {
                "sample_size": 20,
                "win_rate": 0.6,
                "avg_excess_return": 0.03,
                "best_holding_period": 5,
            },
            {
                "sample_size": 10,
                "win_rate": 0.55,
                "avg_excess_return": 0.02,
                "best_holding_period": 5,
            },
        ],
    }

    captured: dict = {}

    class CaptureLLM:
        def chat(self, messages, response_format=None, **kwargs):
            # LLM fallback path 也得验证 sample_size 已经是聚合值
            captured["messages"] = messages
            return BacktestReport(
                sample_size=1,  # 故意写 1, 验证 LLM 给错也会被覆盖
                win_rate=0.0,
                avg_excess_return=0.0,
                confidence=Confidence.HIGH,
                reasoning="LLM 试图覆盖 sample_size",
            )

        def as_langchain_chat_model(self):
            return MagicMock()

    node = create_backtest_agent(CaptureLLM(), tools=_ZeroTools())
    result = node(base_state)
    obj = result["backtest_report_obj"]

    # 关键: 聚合 5+20+10 = 35
    assert obj.sample_size == 35, (
        f"sample_size 应该是聚合值 35, 实际 {obj.sample_size} (=1 即旧 fake 占位 bug)"
    )
    # 35 >= MIN_SAMPLE_SIZE (30) → 不应标 data_backtest_insufficient
    assert obj.failure_pattern != "data_backtest_insufficient", (
        f"聚合后 35 >= 30, 不应再标 data_backtest_insufficient, "
        f"实际 {obj.failure_pattern!r}"
    )


def test_backtest_insufficient_marks_failure_pattern(base_state):
    """F1: 聚合后 sample_size < MIN_SAMPLE_SIZE 时, failure_pattern 必须
    含 ``data_backtest_insufficient`` (不能静默 PASS)。"""
    base_state["tier2_data"] = {
        "backtest_samples": [
            {"sample_size": 3, "win_rate": 0.5, "avg_excess_return": 0.01},
            {"sample_size": 4, "win_rate": 0.6, "avg_excess_return": 0.02},
        ],
    }

    class LLM:
        def chat(self, messages, response_format=None, **kwargs):
            # LLM 故意标 LOW confidence 和空 failure_pattern — 我们要确保
            # backtest_agent 在聚合后样本不足时强制写入 data_backtest_insufficient
            return BacktestReport(
                sample_size=0,
                win_rate=0.0,
                avg_excess_return=0.0,
                confidence=Confidence.LOW,
                reasoning="",
                failure_pattern=None,
            )

        def as_langchain_chat_model(self):
            return MagicMock()

    node = create_backtest_agent(LLM(), tools=_ZeroTools())
    obj = node(base_state)["backtest_report_obj"]

    assert obj.sample_size == 7
    assert (
        obj.failure_pattern and "data_backtest_insufficient" in obj.failure_pattern
    ), f"聚合后 7 < 30, 必须标 data_backtest_insufficient, 实际 {obj.failure_pattern!r}"
    # 样本不足, 不管 LLM 给什么, confidence 最多 MEDIUM
    assert obj.confidence in {Confidence.LOW, Confidence.MEDIUM}


def test_backtest_fake_default_no_longer_1(base_state):
    """F1: ``bt_result.get('sample_size', 1)`` 旧 fake 占位 = 1 已经移除。
    当 tier2 没有 backtest_samples 且工具也失败时, 样本必须是 0, 不是 1。
    """
    base_state["tier2_data"] = {"backtest_samples": []}

    class ErrorTools:
        def run_backtest(self, ticker, trade_date):  # noqa: ARG002
            return {"sample_size": 0, "error": "no data"}

    class LLM:
        def chat(self, messages, response_format=None, **kwargs):
            return BacktestReport(
                sample_size=0,
                win_rate=0.0,
                avg_excess_return=0.0,
                confidence=Confidence.LOW,
                reasoning="",
            )

        def as_langchain_chat_model(self):
            return MagicMock()

    node = create_backtest_agent(LLM(), tools=ErrorTools())
    obj = node(base_state)["backtest_report_obj"]

    assert obj.sample_size == 0, (
        f"无样本时 sample_size 必须是 0, 不应是旧 fake 默认 1, 实际 {obj.sample_size}"
    )
    assert obj.failure_pattern and "data_backtest_insufficient" in obj.failure_pattern


# ============================================================
# F2 — Web 路径调 analyze_multi_agent, 不调 workflow.stream
# ============================================================


def test_web_path_uses_analyze_multi_agent(monkeypatch):
    """F2: ``_run_roundtable_impl`` 必须调 ``TradingSystem.analyze`` (默认
    use_multi_agent=True 即 analyze_multi_agent), 不能再调
    ``system.workflow.stream()``。
    """
    analyze_calls: list[dict] = []
    stream_calls: list[dict] = []

    class _FakeDecision:
        def __init__(self):
            self.decision = "WATCH"
            self.reasons = ["样本充足但信号需复核"]
            self.objections = []

        def model_dump(self, **kwargs):
            return {
                "decision": self.decision,
                "reasons": self.reasons,
                "objections": self.objections,
            }

    class _FakeSystem:
        @staticmethod
        def _load_data(ticker, trade_date):
            return (
                {
                    "market": {"sentiment": "正常", "sentiment_score": 55},
                    "risk": {"st_list": [], "suspended_list": [], "delisting_list": []},
                },
                {
                    "price_data": [{"close": 1, "code": "000001.SZ"}],
                    "factors": [],
                    "events": [],
                },
            )

        def __init__(self, *args, **kwargs):
            # 关键: 给一个 spy workflow.stream, 如果 web 路径还调旧 API,
            # 它会被触发; F2 修复后 web 不应该走这里。
            self.workflow = SimpleNamespace(
                stream=lambda state: (
                    stream_calls.append({"state": state}) or iter([])
                )  # 立即 return iter
            )

        def analyze(self, *args, **kwargs):
            analyze_calls.append({"args": args, "kwargs": kwargs})
            final_state = {
                "company_of_interest": args[0] if args else "000001.SZ",
                "trade_date": kwargs.get("trade_date") or "2026-07-15",
                "risk_check_1": {"verdict": "PASS"},
                "risk_check_2": {"verdict": "PASS"},
                "risk_check_3": {"verdict": "PASS"},
                "backtest_report_obj": BacktestReport(
                    sample_size=30,
                    win_rate=0.55,
                    avg_excess_return=0.02,
                    confidence=Confidence.MEDIUM,
                    reasoning="聚合样本充足",
                ),
                "backtest_report": "样本聚合后 30, 胜率 55%",
                "market_report_obj": MarketReport(
                    market_state="正常",
                    position_cap=0.6,
                    capital_confirmation="资金确认",
                    reasoning="市场正常",
                ),
                "market_report": "市场温度正常, 可正常参与。",
                "round2_state": {
                    "active": True,
                    "completed": True,
                    "summary": "AutoGen 圆桌已汇总",
                    "provider": "autogen",
                    "final_pressure": "neutral",
                    "contradiction_records": [],
                    "unresolved_conflicts": [],
                },
                "system_decision_obj": _FakeDecision(),
                "system_rubric": {"total_score": 5, "recommendation_floor": "WATCH"},
                "final_report": "# 最终报告\n观察为主。",
            }
            return final_state, "# 最终报告\n观察为主。"

    fake_workflow_module = ModuleType("advanced_trading_agent.graph.workflow")
    fake_workflow_module.TradingSystem = _FakeSystem
    monkeypatch.setitem(
        sys.modules,
        "advanced_trading_agent.graph.workflow",
        fake_workflow_module,
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._runtime_context_status",
        lambda: {"memory": {}, "knowledge_base": {}},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._knowledge_snippets", lambda question: []
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console.require_llm_api_key",
        lambda provider: ("test-key", "TEST_API_KEY"),
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._collect_data",
        lambda question, td: (
            "标的数据 000001.SZ",
            [{"name": "标的数据 000001.SZ", "status": "ok", "count": 1}],
        ),
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._persist_conversation_history",
        lambda *args, **kwargs: None,
    )
    # 项目只 ETF/板块/热点（0 0 0 intent 6 位股票代码 → open + 拒绝）。
    # 这里 mock classify 强制走 ticker 路径, 单独保留对个股路径 + use_multi_agent 的覆盖。
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._classify_roundtable_intent",
        lambda q, td: {
            "intent": "ticker",
            "label": "单票分析",
            "ticker": "000001.SZ",
            "sector": None,
            "data_scope": "ticker",
            "route": "DataAgent.run",
            "data_plan": ["日线行情", "资金流", "新闻事件", "因子", "风控"],
            "reason": "测试 mock: 强制 ticker intent",
        },
    )

    events = list(console.run_roundtable("分析 000001.SZ", trade_date="2026-07-15"))

    # 关键: analyze 调了, 且 use_multi_agent=True
    assert analyze_calls, "Web 路径没调到 TradingSystem.analyze"
    assert analyze_calls[0]["kwargs"].get("use_multi_agent") is True, (
        f"Web 路径必须以 use_multi_agent=True 调 analyze, 实际 {analyze_calls[0]['kwargs']}"
    )
    # workflow.stream 没被调用 (F2 修复)
    assert not stream_calls, (
        f"Web 路径不应再调 workflow.stream(), 但被调了 {len(stream_calls)} 次"
    )

    # 还能产出 SSE 事件 (SSE 流式保留)
    agent_speak = [event for event in events if event["type"] == "agent_speak"]
    assert agent_speak, "SSE 事件流被破坏: 没有 agent_speak 事件"
    agents = {event["agent"] for event in agent_speak}
    assert "Market Agent" in agents
    assert "Backtest Agent" in agents
    assert "System Final Decision" in agents


# ============================================================
# F3 — API key 不污染 os.environ
# ============================================================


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
