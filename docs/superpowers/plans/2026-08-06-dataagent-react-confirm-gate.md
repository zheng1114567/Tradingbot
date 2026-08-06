# 数据准备 ReAct Agent + 手动确认 Gate + System Agent 编排 — 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把数据准备升级为真实 ReAct agent（LLM 指挥确定性采集工具），就绪后手动确认 gate 再进 GraphFlow 圆桌，LLM/圆桌失败一律直接报错。

**Architecture:** DataPrep React agent 只调用 tool_nodes 白名单里的确定性采集工具（cache_readiness / data_health / data_coordinator），LLM 负责判断覆盖、写"准备就绪"报告、响应用户"重新采集"指令。web 层加会话状态（确认 gate），SSE 流在 `confirmation_requested` 处挂起，用户确认后带 session_token 续流跑圆桌。System Agent（组长）扩展为"分析问题 + 派发"（确定性路由 + 意图→数据域依赖表）。

**Tech Stack:** LangChain `create_agent` (contract.py 已有封装) / FastAPI SSE / GraphFlow (autogen-agentchat 0.7.5) / 现有 DataCoordinator + scanner + cache_readiness。

**Spec:** `docs/superpowers/specs/2026-08-06-dataagent-react-confirm-gate-design.md`

**工作目录:** `C:\Users\Administrator\Desktop\trading agent\advanced_trading_agent`（Windows，venv 已激活，解释器 `.venv\Scripts\python.exe`，ruff 用 `.venv\Scripts\ruff.exe`）

---

## 文件结构总览

| 文件 | 动作 | 职责 |
|------|------|------|
| `docs/ADR/0019-roundtable-fail-fast.md` | 创建 | 圆桌失败直接报错的 ADR |
| `src/.../roundtable/base_autogen_roundtable.py` | 修改 | fallback result → raise `RoundtableRunError` |
| `tests/test_roundtable_fallback.py` | 修改 | 6 个用例断言 fallback → 断言 raise |
| `src/.../tool_nodes/data_prep_tools.py` | 创建 | DataPrep agent 的 4 个确定性工具 |
| `src/.../tool_nodes/registry.py` | 修改 | 注册 `data_prep` 工具白名单 |
| `tests/test_data_prep_tools.py` | 创建 | 工具白名单/输出结构测试 |
| `src/.../agents/data_prep_agent.py` | 创建 | `DataPrepReactAgent`（ReAct 包装 + 报告 Pydantic） |
| `src/.../agents/specs.py` | 修改 | 注册 `data_prep` AgentSkillSpec（6 段 v1.0.0） |
| `tests/test_data_prep_agent.py` | 创建 | 报告结构/缺口分支测试 |
| `src/.../web/console.py` | 修改 | 会话状态 + confirm endpoint + SSE 拆分 |
| `tests/test_confirm_gate.py` | 创建 | 确认 gate 状态机/幂等/续流测试 |
| `src/.../web/static/console.js` | 修改 | 可折叠进度条 + 报告气泡 + 确认按钮 + 续流 |
| `src/.../web/static/app.css` | 修改 | 折叠/按钮/错误卡片样式 |
| `CHANGELOG.md` | 修改 | 用户可见变化 |
| `harness/AGENT_CONTEXT.md` | 修改 | 架构快照同步 |

---

## Task 1: ADR-0019 — 圆桌失败直接报错

**Files:**
- Create: `docs/ADR/0019-roundtable-fail-fast.md`
- Modify: `src/advanced_trading_agent/roundtable/base_autogen_roundtable.py:584-660`
- Modify: `tests/test_roundtable_fallback.py`
- Modify: `harness/AGENT_CONTEXT.md`（§7.4 fallback 描述一行）

- [x] **Step 1: 写 ADR-0019（文档先行，改动前先记录决策）**

参照 `docs/ADR/0000-template.md` 结构写 `docs/ADR/0019-roundtable-fail-fast.md`：
- 状态：已接受；日期：2026-08-06；决策者：pi + 用户
- 上下文：ADR-0018 §2.6 规定"GraphFlow 失败 → 带 error_code 的 fallback result（不抛异常）"。用户决策：LLM/圆桌失败一律直接报错，不静默降级（用户看不到明确错误）。
- 决策：`_run_autogen_roundtable` 内 4 个 fallback 返回点改为抛 `RoundtableRunError`；调用方（console SSE 流）捕获后 yield `error` 事件。修订 ADR-0018 §2.6。
- 影响：`test_roundtable_fallback.py` 6 例改写；`DETERMINISTIC_FALLBACK` 枚举/`_build_fallback_result` 保留但不再被主路径调用。

- [x] **Step 2: 写失败测试（先验证现有 fallback 行为被取代）**

在 `tests/test_roundtable_fallback.py` 末尾追加：

```python
# ── ADR-0019: 失败路径改为直接报错 (不再返回 fallback result) ──

def test_graphflow_build_error_raises_instead_of_fallback():
    """GraphFlow 构建失败 → 抛 RoundtableRunError, 不返回 fallback result."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableRunError,
    )

    stub = _GraphFlowStub()
    with patch.object(stub, "_build_graph_flow", side_effect=RuntimeError("boom")):
        with pytest.raises(RoundtableRunError) as exc_info:
            asyncio.run(stub.run())
    assert "graphflow_build_error" in str(exc_info.value)


def test_graphflow_timeout_raises_instead_of_fallback():
    """GraphFlow 流超时 → 抛 RoundtableRunError, 不返回 fallback result."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableRunError,
    )

    stub = _GraphFlowStub()
    fake_team = _make_fake_team([], raises=TimeoutError("slow"))
    with patch.object(stub, "_build_graph_flow", return_value=fake_team):
        with pytest.raises(RoundtableRunError):
            asyncio.run(stub.run())


def test_moderator_no_final_json_raises():
    """Moderator 没出 final JSON → 抛 RoundtableRunError."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableRunError,
    )

    stub = _GraphFlowStub()
    fake_team = _make_fake_team(
        [{"type": "TextMessage", "content": "这是讨论不是 JSON"}]
    )
    with patch.object(stub, "_build_graph_flow", return_value=fake_team):
        with pytest.raises(RoundtableRunError):
            asyncio.run(stub.run())
```

- [x] **Step 3: 运行测试确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_roundtable_fallback.py -q`
Expected: 新 3 例 FAIL（`RoundtableRunError` 不存在 / 旧行为返回 fallback 不抛错）；旧用例 6 例仍 PASS

- [x] **Step 4: 实现 — base_autogen_roundtable.py 改 fallback 为 raise**

修改 `_run_autogen_roundtable` 内 4 个 fallback 返回点（`base_autogen_roundtable.py:584-660`）。先加异常类（放在 `RoundtableStatus` 枚举附近）：

```python
class RoundtableRunError(RuntimeError):
    """GraphFlow 圆桌失败 (ADR-0019): 直接报错, 不再返回 fallback result.

    属性与 BaseRoundtableResult 的 error 字段对齐, 方便上层 SSE error 事件透出。
    """

    def __init__(
        self,
        reason: str,
        *,
        error_code: str,
        raw_messages: list[dict[str, Any]] | None = None,
    ):
        self.reason = reason
        self.error_code = error_code
        self.raw_messages = raw_messages or []
        super().__init__(f"{error_code}: {reason}")
```

4 个返回点逐一改为 raise（保留日志）：

```python
        try:
            team = self._build_graph_flow(agents, task=task)
        except Exception as exc:
            logger.error("GraphFlow build failed: %s", exc)
            raise RoundtableRunError(
                reason=f"graphflow_build_error: {type(exc).__name__}: {exc}",
                error_code="graphflow_build_error",
            ) from exc
```

```python
        graph_msgs, graph_error = await self._collect_team_messages(
            team, task, agents, agent_started_at
        )
        if graph_error is not None:
            raise RoundtableRunError(
                reason=graph_error,
                error_code=graph_error.split(":", 1)[0].strip(),
                raw_messages=graph_msgs,
            )
```

```python
        if not _is_moderator_final_json(
            [m for m in graph_msgs if m.get("type") == "TextMessage"]
        ):
            logger.warning("GraphFlow 未收敛: Moderator 没有输出 final JSON")
            raise RoundtableRunError(
                reason="moderator_final_json_missing",
                error_code="moderator_final_json_missing",
                raw_messages=graph_msgs,
            )
```

`_parse_output_or_fallback` 改为 `_parse_output_or_raise`（内部 fallback return 改 raise，error_code=`moderator_parse_error`）。

同时把模块 docstring / `_run_autogen_roundtable` docstring 里"绝不抛异常 / fallback result"的描述改为 ADR-0019 语义。`_build_fallback_result` 方法保留（`DETERMINISTIC_FALLBACK` 枚举保留），但加注释"ADR-0019: 主路径不再调用"。

- [x] **Step 5: 更新旧测试断言（fallback → raise）**

改写 `tests/test_roundtable_fallback.py` 原有 6 例：`assert result.status == RoundtableStatus.FAILED` 等断言改为 `pytest.raises(RoundtableRunError)`。检查该文件里是否有直接断言 `_build_fallback_result` 的用例，一并改为断言 raise。

- [x] **Step 6: 跑测试 + 查调用方**

Run: `.venv\Scripts\python.exe -m pytest tests/test_roundtable_fallback.py -q`
Expected: 全部 PASS

Run: `.venv\Scripts\python.exe -m pytest -m "not live and not network and not e2e and not slow" -q --tb=line 2>&1 | tail -5`
Expected: 无新增失败（已知 2 个 flaky：`test_freshness_read_only` / `test_resolve_starts_background_once`，base 上同样失败，与本任务无关）

Run: `grep -rn "_build_fallback_result\|DETERMINISTIC_FALLBACK" src/ | grep -v pyc`
Expected: 确认主路径不再调用 fallback（如有其他调用方，逐一评估是否同样改 raise）

- [x] **Step 7: Commit**

```bash
git add docs/ADR/0019-roundtable-fail-fast.md src/advanced_trading_agent/roundtable/base_autogen_roundtable.py tests/test_roundtable_fallback.py harness/AGENT_CONTEXT.md
git commit -m "feat(roundtable): ADR-0019 圆桌失败直接报错, 删 fallback result 路径"
```

---

## Task 2: DataPrep 工具白名单

**Files:**
- Create: `src/advanced_trading_agent/tool_nodes/data_prep_tools.py`
- Modify: `src/advanced_trading_agent/tool_nodes/registry.py`
- Test: `tests/test_data_prep_tools.py`

- [x] **Step 1: 写失败测试**

`tests/test_data_prep_tools.py`:

```python
"""DataPrep agent 工具白名单测试 (ADR-0019 设计文档 §4)."""

from __future__ import annotations

from advanced_trading_agent.tool_nodes import data_prep_tools
from advanced_trading_agent.tool_nodes.registry import (
    AGENT_TOOL_NAMES,
    get_agent_tools,
    get_allowed_tool_names,
)


def test_data_prep_tool_whitelist_registered():
    """data_prep agent 注册了 4 个确定性工具, 且白名单可查询."""
    names = get_allowed_tool_names("data_prep")
    assert set(names) == {
        "check_cache_readiness",
        "check_data_health",
        "trigger_data_collection",
        "get_coverage_report",
    }
    tools = get_agent_tools("data_prep")
    assert len(tools) == 4


def test_data_prep_whitelist_excludes_vendor_tools():
    """白名单不得包含 vendor 层工具 (akshare/baostock/mootdx 等)."""
    all_names = set(AGENT_TOOL_NAMES["data_prep"])
    vendor_names = {
        name
        for name in all_names
        if any(
            v in name
            for v in ("akshare", "baostock", "mootdx", "tushare", "eastmoney")
        )
    }
    assert vendor_names == set()


def test_check_cache_readiness_returns_snapshot(tmp_path):
    """check_cache_readiness 返回 readiness 快照 (status/score/items)."""
    from advanced_trading_agent.data_agent import cache_readiness

    def fake_build(trade_date=None, **_kwargs):
        return {"status": "ready", "score": 92, "items": [], "remediation": []}

    import advanced_trading_agent.tool_nodes.data_prep_tools as dpt

    monkeypatch_fake = __import__("unittest.mock", fromlist=["patch"]).patch
    # 直接 monkeypatch 模块内引用, 见 Step 4 实现
    with monkeypatch_fake.object(cache_readiness, "build_local_cache_readiness", fake_build):
        result = dpt.check_cache_readiness("2026-08-06")
    assert result["status"] == "ready"
    assert result["score"] == 92
```

注意：`tmp_path`/`monkeypatch` fixture 由 pytest 提供；上面 `monkeypatch_fake` 只是占位，实际测试直接声明 `monkeypatch` fixture 并用 `monkeypatch.setattr(cache_readiness, "build_local_cache_readiness", fake_build)`，然后调用 `dpt.check_cache_readiness("2026-08-06")`（实现里 `from ..data_agent import cache_readiness` 在函数内 import，保证可 patch）。

- [x] **Step 2: 运行确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_data_prep_tools.py -q`
Expected: FAIL（模块不存在 / registry 无 data_prep key）

- [x] **Step 3: 实现 data_prep_tools.py**

`src/advanced_trading_agent/tool_nodes/data_prep_tools.py`:

```python
"""DataPrep React agent 的确定性采集工具 (白名单, 无 vendor 层).

设计约束 (spec 2026-08-06 §7): LLM 只能通过这些工具触发采集,
工具内部仍是确定性供应商链 (DataCoordinator / scanner / cache_readiness)。
LLM 直接调 vendor 层 (akshare/baostock/mootdx) = 违规, 由 registry 白名单拒绝。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def check_cache_readiness(trade_date: str = "") -> dict[str, Any]:
    """返回本地缓存就绪快照 (status/score/items/remediation). 只读, 不采集."""
    from ..data_agent import cache_readiness

    td = trade_date or _today_iso()
    try:
        return cache_readiness.build_local_cache_readiness(td)
    except Exception as exc:  # pragma: no cover - 防御
        logger.warning("check_cache_readiness failed: %s", exc)
        return {
            "status": "unknown",
            "score": 0,
            "items": [],
            "remediation": [f"readiness 检查失败: {exc}"],
        }


def check_data_health(domain: str = "") -> dict[str, Any]:
    """返回指定数据域的健康快照 (可用/降级/失败). 只读."""
    from ..data_agent import data_health

    try:
        report = data_health.build_daily_health_report()
    except Exception as exc:  # pragma: no cover - 防御
        logger.warning("check_data_health failed: %s", exc)
        return {"domain": domain, "status": "unknown", "detail": str(exc)}
    return report


def trigger_data_collection(
    trade_date: str = "", domains: str = "", **_kwargs: Any
) -> dict[str, Any]:
    """触发确定性采集 (DataCoordinator.refresh), 返回采集报告.

    进度条由 console 层的日志桥 (`_stream_build_cache_progress`) 转发,
    工具本身只负责触发并返回结果。
    """
    from ..data_agent.data_coordinator import DataCoordinator

    td = trade_date or _today_iso()
    try:
        coord = DataCoordinator()
        report = coord.refresh(trade_date=td)
        return {
            "status": "ok" if not getattr(report, "errors", None) else "degraded",
            "trade_date": td,
            "refreshed": list(getattr(report, "refreshed", []) or []),
            "errors": [str(e) for e in (getattr(report, "errors", None) or [])][:20],
            "detail": str(report),
        }
    except Exception as exc:  # pragma: no cover - 防御
        logger.warning("trigger_data_collection failed: %s", exc)
        return {"status": "failed", "trade_date": td, "detail": str(exc)}


def get_coverage_report(trade_date: str = "") -> dict[str, Any]:
    """汇总覆盖/缺口 (readiness + health), 供 LLM 写报告用. 只读."""
    readiness = check_cache_readiness(trade_date)
    health = check_data_health()
    return {
        "trade_date": trade_date or _today_iso(),
        "readiness": readiness,
        "health": health,
        "coverage_score": readiness.get("score", 0),
        "gaps": [
            item.get("id")
            for item in (readiness.get("items") or [])
            if item.get("status") in ("missing", "warn")
        ],
    }


def _today_iso() -> str:
    from datetime import date

    return date.today().isoformat()
```

- [x] **Step 4: registry.py 注册 data_prep 白名单**

在 `registry.py` 的 `AGENT_TOOL_NAMES` 加一组：

```python
    "data_prep": (
        "check_cache_readiness",
        "check_data_health",
        "trigger_data_collection",
        "get_coverage_report",
    ),
```

在 `_TOOLS_BY_NAME` 注册（import 顶部加）：

```python
from .data_prep_tools import (
    check_cache_readiness,
    check_data_health,
    get_coverage_report,
    trigger_data_collection,
)
```

```python
    "check_cache_readiness": check_cache_readiness,
    "check_data_health": check_data_health,
    "trigger_data_collection": trigger_data_collection,
    "get_coverage_report": get_coverage_report,
```

- [x] **Step 5: 跑测试 + ruff**

Run: `.venv\Scripts\python.exe -m pytest tests/test_data_prep_tools.py -q`
Expected: PASS

Run: `.venv\Scripts\ruff.exe check src/advanced_trading_agent/tool_nodes/data_prep_tools.py src/advanced_trading_agent/tool_nodes/registry.py tests/test_data_prep_tools.py`
Expected: All checks passed!

- [x] **Step 6: Commit**

```bash
git add src/advanced_trading_agent/tool_nodes/data_prep_tools.py src/advanced_trading_agent/tool_nodes/registry.py tests/test_data_prep_tools.py
git commit -m "feat(tool_nodes): DataPrep 工具白名单 (check/collect/coverage, 无 vendor 层)"
```

---

## Task 3: DataPrepReactAgent

**Files:**
- Create: `src/advanced_trading_agent/agents/data_prep_agent.py`
- Modify: `src/advanced_trading_agent/agents/specs.py`
- Test: `tests/test_data_prep_agent.py`

- [x] **Step 1: 写失败测试**

`tests/test_data_prep_agent.py`:

```python
"""DataPrepReactAgent 测试 (spec 2026-08-06 §4/§8)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from advanced_trading_agent.agents.data_prep_agent import (
    DataPrepReport,
    DataPrepReactAgent,
)
from advanced_trading_agent.tool_nodes.registry import get_allowed_tool_names


def test_report_model_status_enum():
    """DataPrepReport.status 只允许 ready/degraded/insufficient."""
    r = DataPrepReport(
        status="ready",
        coverage_score=92,
        domains_covered=["行情", "新闻"],
        gaps=[],
        degraded=[],
        summary="数据就绪",
    )
    assert r.status == "ready"


def test_agent_builds_react_agent_with_whitelisted_tools():
    """build() 用白名单工具 + response_format 构造 ReAct agent."""
    llm = MagicMock()
    llm.as_langchain_chat_model.return_value = MagicMock()
    agent = DataPrepReactAgent(llm=llm)
    built = agent.build()
    assert built is not None
    assert agent.tool_names == set(get_allowed_tool_names("data_prep"))


def test_prepare_runs_agent_and_returns_report(monkeypatch):
    """prepare() 调 run_react_agent, 返回 (report, tool_trace)."""
    llm = MagicMock()
    agent = DataPrepReactAgent(llm=llm)
    fake_report = DataPrepReport(
        status="ready", coverage_score=90, domains_covered=["行情"],
        gaps=[], degraded=[], summary="ok",
    )
    monkeypatch.setattr(
        "advanced_trading_agent.agents.data_prep_agent.run_react_agent",
        lambda *a, **k: (fake_report, [{"tool": "check_cache_readiness", "args": {}}]),
    )
    report, trace = agent.prepare("今天行情怎么样", trade_date="2026-08-06")
    assert report is fake_report
    assert trace[0]["tool"] == "check_cache_readiness"
```

- [x] **Step 2: 运行确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_data_prep_agent.py -q`
Expected: FAIL（模块不存在）

- [x] **Step 3: 实现 data_prep_agent.py**

`src/advanced_trading_agent/agents/data_prep_agent.py`:

```python
"""DataPrep React Agent — 数据准备阶段的 LLM 指挥者.

真实 ReAct agent (方案 A, spec 2026-08-06): LLM 只调用 tool_nodes 白名单
里的确定性采集工具, 判断覆盖是否足够 → 决定是否触发采集 → 输出
DataPrepReport (准备就绪报告). 绝不直接调 vendor 层; 数据不足必须写
"数据不足", 不补造 (AGENTS.md 圆桌规则).

类名避开 data_agent/data_agent.py 的 DataAgent (6 阶段确定性流水线)。
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field

from ..llm.client import LLMClient
from ..tool_nodes.registry import get_agent_tools, get_allowed_tool_names
from .contract import build_react_agent, run_react_agent

logger = logging.getLogger(__name__)


class DataPrepReport(BaseModel):
    """数据准备就绪报告 (LLM 结构化输出)."""

    status: str = Field(
        ..., description="ready | degraded | insufficient (数据不足时强制 insufficient)"
    )
    coverage_score: int = Field(..., ge=0, le=100)
    domains_covered: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list, description="缺失/未覆盖的数据域")
    degraded: list[str] = Field(default_factory=list, description="降级使用的数据域")
    summary: str = Field(..., description="自然语言总结, 面向用户")


class DataPrepReactAgent:
    """数据准备 ReAct agent 包装."""

    def __init__(self, llm: LLMClient | None = None) -> None:
        if llm is None:
            from ..core._common import get_llm

            llm = get_llm()
        self._llm = llm
        self.tool_names = set(get_allowed_tool_names("data_prep"))
        self._agent = None

    def build(self) -> Any | None:
        """构造 LangGraph prebuilt ReAct agent (白名单工具)."""
        if self._agent is not None:
            return self._agent
        self._agent = build_react_agent(
            llm=self._llm,
            tools=get_agent_tools("data_prep"),
            system_prompt=_DATA_PREP_SYSTEM_PROMPT,
            response_format=DataPrepReport,
        )
        return self._agent

    def prepare(
        self, question: str, trade_date: str | None = None
    ) -> tuple[DataPrepReport | None, list[dict[str, Any]]]:
        """跑一轮数据准备: LLM 指挥工具 → 返回 (报告, 工具调用轨迹).

        LLM 失败 → 抛 RuntimeError (ADR-0019: 直接报错, 不降级)。
        """
        agent = self.build()
        if agent is None:
            raise RuntimeError("DataPrep React agent 构建失败 (LLM 不可用)")
        task = (
            f"交易日: {trade_date or '今天'}\n"
            f"用户问题: {question}\n"
            "请检查数据覆盖 (check_cache_readiness / get_coverage_report), "
            "不足则触发采集 (trigger_data_collection), 再复查覆盖, "
            "最后输出 DataPrepReport。数据不足时 status 必须为 insufficient, "
            "gaps 列明缺失域, 不得编造数据。"
        )
        report, trace = run_react_agent(agent, task)
        if report is None:
            raise RuntimeError("DataPrep React agent 未产出结构化报告 (LLM 失败)")
        return report, trace


_DATA_PREP_SYSTEM_PROMPT = """\
你是 DataPrep Agent, 钱盾·圆桌的数据准备指挥者。

职责: 检查数据覆盖 → 不足则触发确定性采集 → 汇总成"准备就绪"报告。
规则:
1. 只用白名单工具 (check_cache_readiness / check_data_health /
   trigger_data_collection / get_coverage_report), 绝不直接调用数据供应商。
2. 数据不足必须输出 status=insufficient + gaps 列明缺失域, 禁止编造数字。
3. 采集后复查覆盖再定稿报告; 多次采集仍不足 → insufficient。
4. 报告给用户看, 用中文, summary 一句话说清"哪些就绪、哪些缺口、能否分析"。
"""

# ── spec 注册 (Task 3 Step 5 在 specs.py 补 AgentSkillSpec, 见下) ──
```

- [x] **Step 4: 跑测试确认通过**

Run: `.venv\Scripts\python.exe -m pytest tests/test_data_prep_agent.py -q`
Expected: PASS

- [x] **Step 5: specs.py 注册 data_prep spec（6 段 v1.0.0）**

在 `specs.py` 的 `_SKILLS`（或等价的 spec 字典）追加 `"data_prep"` 条目（复制现有 agent 的注册格式，参考 `"system"` 条目写法）：

```python
    # ── 11. data_prep (新增, ADR-0019 设计文档) ────────────
    # 注意: specs.py 不 import agents 模块 (避免循环依赖), 以下 prompt 字符串
    # 与 data_prep_agent.py 的 _DATA_PREP_SYSTEM_PROMPT 内容保持一致 (两处同源)。
    "data_prep": AgentSkillSpec(
        key="data_prep",
        display_name="DataPrep Agent",
        version="1.0.0",
        description="数据准备指挥者: 检查覆盖 → 触发确定性采集 → 输出准备就绪报告",
        fallback_system_prompt=(
            "你是 DataPrep Agent, 钱盾·圆桌的数据准备指挥者。"
            "检查数据覆盖 → 不足则触发确定性采集 → 汇总成准备就绪报告。"
            "只用白名单工具, 禁止直接调数据供应商; 数据不足必须 insufficient + gaps, 禁止编造。"
        ),
        react_prompt=(
            "你是 DataPrep Agent, 钱盾·圆桌的数据准备指挥者。"
            "检查数据覆盖 → 不足则触发确定性采集 → 汇总成准备就绪报告。"
            "只用白名单工具, 禁止直接调数据供应商; 数据不足必须 insufficient + gaps, 禁止编造。"
        ),
        roundtable_focus="数据准备, 不参与圆桌投票",
        role_contract=(
            "你是 DataPrep Agent, 数据准备指挥者。"
            "检查数据覆盖, 不足则触发确定性采集, 输出 DataPrepReport"
            "(status=ready|degraded|insufficient)。"
        ),
        input_contract=(
            "- question: 用户问题\n"
            "- trade_date: 交易日\n"
            "- 工具: check_cache_readiness / check_data_health / "
            "trigger_data_collection / get_coverage_report"
        ),
        output_contract=(
            "DataPrepReport: status(ready|degraded|insufficient), "
            "coverage_score(int 0-100), domains_covered, gaps, degraded, summary"
        ),
        boundary_rules=(
            "1. 只用白名单工具, 禁止直接调数据供应商",
            "2. 数据不足必须 insufficient + gaps, 禁止编造",
            "3. 采集后复查覆盖再定稿",
            "4. 不参与圆桌投票, 只服务数据准备段",
        ),
        failure_modes=(
            "IF LLM 未产出报告 → 上层直接报错 (ADR-0019)",
            "IF 多次采集仍不足 → insufficient",
            "IF 工具异常 → 报告 degraded 并说明",
        ),
        reject_phrases=(
            "我估计数据是",
            "大约有 500 条",
            "直接调用 akshare",
        ),
        few_shot_examples=(
            "正例: 检查覆盖发现缺口(northbound) → 触发采集 → 复查就绪 → ready",
            "反例: 没采集就输出 ready 并编造覆盖数",
        ),
    ),
```

    实现: specs.py 内联 prompt 字符串 (不 import agents 模块, 避免循环依赖);
    与 data_prep_agent.py 的 _DATA_PREP_SYSTEM_PROMPT 两处同源, 保持一致。

- [x] **Step 6: 更新 specs 计数注释 + 跑测试 + ruff**

Run: `.venv\Scripts\python.exe -m pytest tests/test_data_prep_agent.py tests/test_specs_v2.py -q`
Expected: PASS（若 test_specs_v2 断言 spec 数量/keys，同步更新数字，参照 base 时 10 keys 的写法）

Run: `.venv\Scripts\ruff.exe check src/advanced_trading_agent/agents/data_prep_agent.py src/advanced_trading_agent/agents/specs.py tests/test_data_prep_agent.py`
Expected: All checks passed!

- [x] **Step 7: Commit**

```bash
git add src/advanced_trading_agent/agents/data_prep_agent.py src/advanced_trading_agent/agents/specs.py tests/test_data_prep_agent.py
git commit -m "feat(agents): DataPrep React Agent + AgentSkillSpec v1.0.0"
```

---

## Task 4: 确认 gate 会话状态 + SSE 拆分

**Files:**
- Modify: `src/advanced_trading_agent/web/console.py`
- Test: `tests/test_confirm_gate.py`

- [x] **Step 1: 写失败测试**

`tests/test_confirm_gate.py`:

```python
"""确认 gate 会话状态测试 (spec 2026-08-06 §5/§8)."""

from __future__ import annotations

import threading

from advanced_trading_agent.web import console as c


def _reset_sessions():
    with c._DATA_PREP_LOCK:
        c._DATA_PREP_SESSIONS.clear()


def test_create_session_and_mark_ready():
    _reset_sessions()
    token = c._create_data_prep_session(trade_date="2026-08-06")
    assert token and token in c._DATA_PREP_SESSIONS
    assert c._is_data_ready(token) is False

    c._mark_data_ready(token, {"coverage_score": 92})
    assert c._is_data_ready(token) is True
    assert c._DATA_PREP_SESSIONS[token]["coverage"]["coverage_score"] == 92


def test_confirm_is_idempotent():
    _reset_sessions()
    token = c._create_data_prep_session(trade_date="2026-08-06")
    c._mark_data_ready(token, {})
    assert c.confirm_data_prep(token) is True   # 第一次确认成功
    assert c.confirm_data_prep(token) is True   # 幂等, 不报错


def test_confirm_unknown_token_returns_false():
    _reset_sessions()
    assert c.confirm_data_prep("no-such-token") is False


def test_confirm_requires_ready_state():
    """未 mark_ready 的 session 确认失败 (数据没准备好不许进圆桌)."""
    _reset_sessions()
    token = c._create_data_prep_session(trade_date="2026-08-06")
    assert c.confirm_data_prep(token) is False
```

- [x] **Step 2: 运行确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_confirm_gate.py -q`
Expected: FAIL（`_DATA_PREP_SESSIONS` / `confirm_data_prep` 不存在）

- [x] **Step 3: 实现会话状态 + confirm endpoint**

在 `console.py` 顶部（模块级，放在 `_LIVE_RUN_LOCK` 附近）加：

```python
# ── 数据准备确认 gate (spec 2026-08-06 §4/§5) ────────────────
# 内存态会话: session_token → {trade_date, data_ready, coverage}
# 首版不持久化 (YAGNI): 刷新/重启后需重新提问。
_DATA_PREP_SESSIONS: dict[str, dict[str, Any]] = {}
_DATA_PREP_LOCK = threading.Lock()
_DATA_PREP_TOKEN_TTL_SECONDS = 3600


def _create_data_prep_session(trade_date: str) -> str:
    token = uuid.uuid4().hex
    with _DATA_PREP_LOCK:
        _DATA_PREP_SESSIONS[token] = {
            "trade_date": trade_date,
            "data_ready": False,
            "coverage": {},
            "created_at": time.time(),
        }
    return token


def _is_data_ready(token: str) -> bool:
    with _DATA_PREP_LOCK:
        session = _DATA_PREP_SESSIONS.get(token)
        if not session:
            return False
        if time.time() - session.get("created_at", 0) > _DATA_PREP_TOKEN_TTL_SECONDS:
            return False
        return bool(session.get("data_ready"))


def _mark_data_ready(token: str, coverage: dict[str, Any]) -> None:
    with _DATA_PREP_LOCK:
        if token in _DATA_PREP_SESSIONS:
            _DATA_PREP_SESSIONS[token]["data_ready"] = True
            _DATA_PREP_SESSIONS[token]["coverage"] = coverage


def confirm_data_prep(token: str) -> bool:
    """用户点确认: 校验会话存在 + 数据已就绪 (幂等)."""
    with _DATA_PREP_LOCK:
        session = _DATA_PREP_SESSIONS.get(token)
        if not session:
            return False
        if time.time() - session.get("created_at", 0) > _DATA_PREP_TOKEN_TTL_SECONDS:
            return False
        if not session.get("data_ready"):
            return False
        return True
```

新增 endpoint（放在 `api_roundtable_audit` 附近）：

```python
@app.post("/api/v1/roundtable/confirm")
async def api_roundtable_confirm(payload: dict[str, Any]):
    """确认数据就绪 → 解锁续流 (幂等). 失败返回 404/409 语义."""
    token = str(payload.get("session_token") or "").strip()
    if not token:
        return JSONResponse(
            content={"type": "error", "message": "missing session_token"}, status_code=400
        )
    if not confirm_data_prep(token):
        return JSONResponse(
            content={
                "type": "locked",
                "message": "数据准备未就绪或会话已过期 — 请重新提问",
            },
            status_code=200,
        )
    return JSONResponse(
        content={"type": "confirmed", "ok": True, "session_token": token}, status_code=200
    )
```

- [x] **Step 4: 跑测试确认通过**

Run: `.venv\Scripts\python.exe -m pytest tests/test_confirm_gate.py -q`
Expected: PASS

- [x] **Step 5: SSE 拆分 — run_roundtable 加 session_token 分支**

`run_roundtable` 签名加参数：

```python
def run_roundtable(
    question: str,
    *,
    trade_date: str | None = None,
    conversation_id: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    session_token: str | None = None,
) -> Generator[dict, None, None]:
```

market_hotspot 分支（`console.py:1953-2029` 区域）改成两段式：

```python
        if intent.get("intent") == "market_hotspot":
            if session_token:
                # ── 续流段: 用户已确认, 校验后直接跑圆桌 ──
                if not _is_data_ready(session_token):
                    yield {
                        "type": "error",
                        "message": "数据准备未确认或会话已过期 — 请重新提问",
                    }
                    return
                session = _DATA_PREP_SESSIONS.get(session_token)
                yield {"type": "confirmation_accepted", "session_token": session_token}
                data_context = str(
                    (session or {}).get("coverage", {}).get("data_context") or ""
                )
                data_items = list(
                    (session or {}).get("coverage", {}).get("data_items") or []
                )
                yield from _run_market_hotspot_roundtable_with_events(
                    q, td, data_context, data_items, conversation_id,
                    provider, model, api_key,
                )
                return

            # ── 准备段: 数据准备 + LLM 报告 + 等待确认 ──
            try:
                for ev in _stream_build_cache_progress(td):
                    yield ev
            except Exception as exc:
                logger.warning("build_cache progress stream failed: %s", exc)
            try:
                bundle, context = _scan_market_hotspots(td)
                snapshot = _market_data_quality_snapshot(bundle, context)
                data_context = _format_data_quality_audit(snapshot)
                data_items = list(snapshot.get("items", []) or [])
            except Exception as exc:
                logger.warning("market hotspot scan failed: %s", exc)
                safe_message = safe_error_message(exc)
                snapshot = {"coverage_score": 0, "route_attempt_count": 0,
                            "items": [], "remediation": [safe_message]}
                data_context = f"市场热点扫描失败: {safe_message}"
                data_items = []
            yield {"type": "data_source", "data_scope": "market_wide",
                   "items": data_items, "snapshot": snapshot, "msg": data_context}
            yield {"type": "data_quality", "snapshot": snapshot, "msg": data_context}
            yield {"type": "evidence_kpi",
                   "items": _evidence_kpi_from_data_items(data_items)}
            # LLM 准备就绪报告 (ADR-0019: 失败直接报错)
            try:
                from ..agents.data_prep_agent import DataPrepReactAgent

                report, trace = DataPrepReactAgent().prepare(q, trade_date=td)
            except Exception as exc:
                logger.error("data prep agent failed: %s", exc)
                yield {"type": "error",
                       "message": f"数据准备失败: {safe_error_message(exc)}"}
                return
            coverage = {
                "coverage_score": report.coverage_score,
                "status": report.status,
                "gaps": report.gaps,
                "degraded": report.degraded,
                "summary": report.summary,
                "data_context": data_context,
                "data_items": data_items,
            }
            token = _create_data_prep_session(td)
            _mark_data_ready(token, coverage) if report.status != "insufficient" \
                else None
            yield {"type": "data_report", "report": report.model_dump(),
                   "tool_calls": trace}
            yield {"type": "confirmation_requested", "session_token": token,
                   "coverage": coverage}
            return
```

其中 `_run_market_hotspot_roundtable_with_events` 是把原 market_hotspot 圆桌段（含 `_persist_conversation_history` + 异常转 error）抽出的 helper，供准备段确认后续流复用：

```python
def _run_market_hotspot_roundtable_with_events(
    q: str,
    td: str,
    data_context: str,
    data_items: list[dict[str, Any]],
    conversation_id: str | None,
    provider: str | None,
    model: str | None,
    api_key: str | None,
) -> Generator[dict, None, None]:
    """跑 market_hotspot 圆桌并产出 SSE 事件 (verdict 落库 + 异常转 error)."""
    from ..roundtable.market_hotspot_autogen import MarketHotspotRoundtable

    try:
        persisted_verdict = False
        for ev in _run_market_hotspot_roundtable(
            q, trade_date=td, data_context=data_context, data_items=data_items,
            provider=provider, model=model, api_key=api_key,
        ):
            if ev.get("type") == "verdict" and not persisted_verdict:
                _persist_conversation_history(
                    q, str(ev.get("text") or ""), td,
                    {"intent": "market_hotspot"}, conversation_id,
                )
                persisted_verdict = True
            yield ev
    except Exception as exc:
        logger.error("market hotspot roundtable failed: %s", exc)
        yield {"type": "error", "message": f"market_hotspot failed: {safe_error_message(exc)}"}
```

注意：`data_items` 传给 `_run_market_hotspot_roundtable` 的字段名与现有调用保持一致（对照 `console.py:2004` 原调用）。

- [x] **Step 6: api_roundtable_post 透传 session_token**

`api_roundtable_post`（`console.py:3450` 附近）读 payload：

```python
    session_token = str(payload.get("session_token") or "").strip() or None
```

把 `session_token=session_token` 传给 `run_roundtable(...)` 调用（`console.py:3505` 附近）。

- [x] **Step 7: 加续流 SSE 时序测试**

在 `tests/test_confirm_gate.py` 追加：

```python
def test_run_roundtable_prep_emits_confirmation_and_stops():
    """准备段: 数据事件后必须发 confirmation_requested 且不再发圆桌事件."""
    events = list(
        c.run_roundtable(
            "分析今天的半导体板块热点",
            trade_date="2026-08-06",
            session_token=None,
        )
    )
    types = [ev.get("type") for ev in events]
    assert "confirmation_requested" in types
    idx = types.index("confirmation_requested")
    # 确认点之后不允许出现圆桌事件
    assert "verdict" not in types[idx:]
    assert "agent_speak" not in types[idx:]
```

注意：此测试会真实触发 scan（网络/缓存），若 CI 限制，改为 monkeypatch `_scan_market_hotspots` 与 `DataPrepReactAgent().prepare`（见下）：

```python
def test_run_roundtable_prep_confirmation_with_mocks(monkeypatch):
    """用 mock 隔离 scan + LLM, 验证 SSE 时序."""
    monkeypatch.setattr(c, "_scan_market_hotspots", lambda td: (object(), {}))
    monkeypatch.setattr(
        c, "_market_data_quality_snapshot",
        lambda *a, **k: {"coverage_score": 90, "items": [], "remediation": []},
    )
    monkeypatch.setattr(c, "_format_data_quality_audit", lambda s: "audit")
    monkeypatch.setattr(c, "_evidence_kpi_from_data_items", lambda items: [])

    class _FakePrep:
        def prepare(self, question, trade_date=None):
            from advanced_trading_agent.agents.data_prep_agent import DataPrepReport
            return (
                DataPrepReport(status="ready", coverage_score=90,
                               domains_covered=["行情"], gaps=[], degraded=[],
                               summary="就绪"),
                [],
            )

    monkeypatch.setattr(c, "_scan_market_hotspots", lambda td: (object(), {}))
    monkeypatch.setattr(
        c, "_market_data_quality_snapshot",
        lambda *a, **k: {"coverage_score": 90, "items": [], "remediation": []},
    )
    monkeypatch.setattr(c, "_format_data_quality_audit", lambda s: "audit")
    monkeypatch.setattr(c, "_evidence_kpi_from_data_items", lambda items: [])

    class _FakePrep:
        def prepare(self, question, trade_date=None, domains=None):
            from advanced_trading_agent.agents.data_prep_agent import DataPrepReport
            return (
                DataPrepReport(status="ready", coverage_score=90,
                               domains_covered=["行情"], gaps=[], degraded=[],
                               summary="就绪"),
                [],
            )

    # console.py 在函数内 `from ..agents.data_prep_agent import DataPrepReactAgent`,
    # 必须 patch agents 模块属性而非 console 模块属性。
    import unittest.mock as mock

    with mock.patch(
        "advanced_trading_agent.agents.data_prep_agent.DataPrepReactAgent",
        lambda: _FakePrep(),
    ):
        events = list(c.run_roundtable("市场热点", trade_date="2026-08-06"))
    types = [ev.get("type") for ev in events]
    assert types[-1] == "confirmation_requested"
    assert "verdict" not in types

- [x] **Step 8: 跑测试 + ruff + 回归**

Run: `.venv\Scripts\python.exe -m pytest tests/test_confirm_gate.py -q`
Expected: PASS

Run: `.venv\Scripts\ruff.exe check src/advanced_trading_agent/web/console.py tests/test_confirm_gate.py`
Expected: All checks passed!

Run: `.venv\Scripts\python.exe -m pytest tests/test_console.py -q --tb=short 2>&1 | tail -3`
Expected: 无新增失败（若 test_console 存在且断言 run_roundtable 事件序列，同步适配 session_token 分支）

- [x] **Step 9: Commit**

```bash
git add src/advanced_trading_agent/web/console.py tests/test_confirm_gate.py
git commit -m "feat(web): 数据准备确认 gate (SSE 拆分 + session_token 续流)"
```

---

## Task 5: System Agent 路由扩展 + 数据依赖表

**Files:**
- Modify: `src/advanced_trading_agent/web/console.py`
- Test: `tests/test_data_dependency_routing.py`

- [x] **Step 1: 写失败测试**

`tests/test_data_dependency_routing.py`:

```python
"""意图→数据域依赖表 + 路由测试 (spec 2026-08-06 §4/§5)."""

from __future__ import annotations

from advanced_trading_agent.web import console as c


def test_hotspot_requires_full_domains():
    deps = c._data_scope_domains({"intent": "market_hotspot"}, "今天热点")
    assert "northbound" in deps
    assert "limit_up" in deps
    assert "news" in deps


def test_keyword_triggers_domain():
    deps = c._data_scope_domains({"intent": "market_hotspot"}, "北向资金流入情况")
    assert "northbound" in deps


def test_unknown_keyword_no_extra_domains():
    deps = c._data_scope_domains({"intent": "market_hotspot"}, "随便聊聊")
    assert isinstance(deps, set)
```

- [x] **Step 2: 运行确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_data_dependency_routing.py -q`
Expected: FAIL（`_data_scope_domains` 不存在）

- [x] **Step 3: 实现数据依赖表 + _data_scope_domains**

在 `console.py`（`_classify_roundtable_intent` 附近）加：

```python
# ── 意图/关键词 → 数据域依赖表 (spec 2026-08-06 §4) ──────────
# 用于: 1) 决定数据准备段要检查哪些域 2) 后续提问时判断是否需要补数据。
_DATA_DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "northbound": ("北向", "北水", "外资", "northbound"),
    "limit_up": ("涨停", "跌停", "连板", "梯队"),
    "dragon_tiger": ("龙虎榜", "游资", "dragon"),
    "capital_flow": ("资金流", "主力", "净流入", "大单"),
    "news": ("新闻", "消息", "公告", "事件", "政策"),
    "etf": ("etf", "ETF", "场内"),
    "sector": ("板块", "行业", "赛道", "题材"),
}


def _data_scope_domains(intent: dict[str, Any], question: str) -> set[str]:
    """返回该意图+问题需要的数据域集合 (确定性, 零 LLM 成本)."""
    q = (question or "").strip()
    intent_name = str(intent.get("intent") or "")
    domains: set[str] = set()
    if intent_name == "market_hotspot":
        domains |= {
            "board_index", "sector_ranking", "limit_up", "dragon_tiger",
            "northbound", "news", "short_term_signals",
        }
    elif intent_name == "sector":
        domains |= {"sector_ranking", "etf", "news"}
    elif intent.get("ticker"):
        domains |= {"daily", "etf"}
    for domain, keywords in _DATA_DOMAIN_KEYWORDS.items():
        if any(kw in q for kw in keywords):
            domains.add(domain)
    return domains
```

- [x] **Step 4: 路由接入 — 数据准备段按依赖表检查**

在 Task 4 的准备段里，把"需要检查的域"传入 DataPrepReactAgent 的任务提示（Task 3 的 `prepare` 加可选参数 `domains: set[str] | None = None`，追加到 task 文本）：

```python
    def prepare(
        self,
        question: str,
        trade_date: str | None = None,
        domains: set[str] | None = None,
    ) -> tuple[DataPrepReport | None, list[dict[str, Any]]]:
        ...
        domain_note = (
            f"本次重点检查的数据域: {', '.join(sorted(domains))}" if domains else ""
        )
        task = (
            f"交易日: {trade_date or '今天'}\n"
            f"用户问题: {question}\n{domain_note}\n"
            "请检查数据覆盖 ... (同上)"
        )
```

console 侧调用改为：

```python
                domains = _data_scope_domains(intent, q)
                report, trace = DataPrepReactAgent().prepare(
                    q, trade_date=td, domains=domains
                )
```

- [x] **Step 5: 跑测试 + ruff + 回归**

Run: `.venv\Scripts\python.exe -m pytest tests/test_data_dependency_routing.py tests/test_data_prep_agent.py -q`
Expected: PASS

Run: `.venv\Scripts\ruff.exe check src/advanced_trading_agent/web/console.py src/advanced_trading_agent/agents/data_prep_agent.py tests/test_data_dependency_routing.py`
Expected: All checks passed!

- [x] **Step 6: Commit**

```bash
git add src/advanced_trading_agent/web/console.py src/advanced_trading_agent/agents/data_prep_agent.py tests/test_data_dependency_routing.py
git commit -m "feat(web): System Agent 路由 — 意图→数据域依赖表驱动数据准备范围"
```

---

## Task 6: 前端（可折叠进度条 + 报告气泡 + 确认按钮 + 续流）

**Files:**
- Modify: `src/advanced_trading_agent/web/static/console.js`
- Modify: `src/advanced_trading_agent/web/static/app.css`

- [ ] **Step 1: 确认现有钩子**

Run: `grep -n "case 'data_quality'\|appendSystemTurn\|function streamRoundtable\|renderBuildCacheProgress" src/advanced_trading_agent/web/static/console.js`
Expected: 输出 4 处位置（SSE 事件分发、系统消息、流入口、进度渲染）——改前端前先读这几处代码，确保事件 handler 结构和现有 `case 'data_start'` 一致。

- [ ] **Step 2: SSE 事件处理 — data_report / confirmation_requested / confirmation_accepted**

在 `console.js` 的事件分发（`case 'data_quality'` 附近）追加 3 个 case：

```javascript
      case 'data_report':
        setPhase('data', ev.report?.status === 'ready' ? 'done' : 'warn');
        appendSystemTurn('数据准备报告', ev.report?.summary || '数据准备完成。', 'data', ev.report?.status === 'ready' ? 'ok' : 'warn');
        renderPrepReport(ev.report || {}, ev.tool_calls || []);
        break;
      case 'confirmation_requested':
        setPhase('data', 'done');
        renderConfirmationGate(ev.session_token, ev.coverage || {});
        break;
      case 'confirmation_accepted':
        appendSystemTurn('已确认', '数据就绪确认通过，开始圆桌分析。', 'context', 'ok');
        break;
```

- [ ] **Step 3: 新增 renderPrepReport / renderConfirmationGate / 续流**

在 `console.js` 加 3 个函数（放在 `renderBuildCacheProgress` 附近）：

```javascript
  function renderPrepReport(report, toolCalls) {
    const el = document.createElement('div');
    el.className = 'prep-report';
    const badge = report.status === 'ready' ? '✅' : report.status === 'degraded' ? '⚠️' : '🛑';
    el.innerHTML = `
      <div class="prep-report-head">
        <strong>${badge} 数据准备${report.status === 'ready' ? '就绪' : report.status === 'degraded' ? '部分降级' : '数据不足'}</strong>
        <span class="prep-score">覆盖 ${report.coverage_score}/100</span>
      </div>
      <div class="prep-report-body">${esc(report.summary || '')}</div>
      ${(report.gaps || []).length ? `<div class="prep-report-gaps">缺口: ${esc((report.gaps || []).join('、'))}</div>` : ''}
      ${(toolCalls || []).length ? `<details class="prep-trace"><summary>工具调用轨迹</summary><pre>${esc(JSON.stringify(toolCalls, null, 2))}</pre></details>` : ''}
    `;
    $('rtData').appendChild(el);
  }

  function renderConfirmationGate(sessionToken, coverage) {
    const el = document.createElement('div');
    el.className = 'confirmation-gate';
    const insufficient = coverage.status === 'insufficient';
    el.innerHTML = `
      <div class="confirmation-gate-body">
        ${insufficient
          ? '<strong>⚠️ 数据准备不完整</strong><p>可在输入框输入「重新采集」或「补 XX 数据」后重试。</p>'
          : `<strong>✅ 数据已就绪</strong><p>${esc(coverage.summary || '')}</p>`}
      </div>
      ${insufficient ? '' : `<button class="confirm-btn" data-token="${esc(sessionToken)}">确认，开始圆桌分析</button>`}
    `;
    $('rtData').appendChild(el);
    el.querySelector('.confirm-btn')?.addEventListener('click', () => {
      onConfirmData(sessionToken);
    });
  }

  async function onConfirmData(sessionToken) {
    try {
      const resp = await fetch('/api/v1/roundtable/confirm', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_token: sessionToken }),
      });
      const data = await resp.json();
      if (data.type === 'confirmed') {
        appendSystemTurn('确认成功', '正在续流圆桌分析…', 'context', 'ok');
        streamRoundtable('/api/v1/roundtable/run', lastQuestion, { sessionToken });
      } else {
        appendSystemTurn('确认失败', data.message || '数据准备会话已过期，请重新提问。', 'context', 'err');
      }
    } catch (e) {
      appendSystemTurn('确认失败', String(e), 'context', 'err');
    }
  }
```

- [ ] **Step 4: streamRoundtable 支持 sessionToken + 可折叠进度条**

`streamRoundtable(endpoint, q, options)` 的 POST body 加 `session_token`（从 options 读）；数据准备阶段把现有进度卡包成可折叠容器（header 常显 + `<details>` 展开详情，复用现有 `progress-list`）：

```javascript
      if (options.sessionToken) {
        body.session_token = options.sessionToken;
      }
```

进度条折叠（在 `renderBuildCacheProgress` 渲染处，把进度内容包进 `<details class="prep-progress-details"><summary>数据准备中…</summary>...`，header 用 `setLiveStatus` 常显阶段文字）。

- [ ] **Step 5: app.css 加样式**

`src/advanced_trading_agent/web/static/app.css` 追加：

```css
/* 数据准备 ReAct 报告 + 确认 gate (spec 2026-08-06) */
.prep-report { margin: 8px 0; padding: 10px 12px; border: 1px solid var(--border, #ddd); border-radius: 8px; background: var(--bg-soft, #fafafa); }
.prep-report-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
.prep-score { font-size: 12px; color: #666; }
.prep-report-gaps { margin-top: 6px; font-size: 12px; color: #b4541e; }
.prep-trace { margin-top: 6px; font-size: 12px; }
.confirmation-gate { margin: 10px 0; padding: 12px; border: 1px solid #2e7d32; border-radius: 8px; background: #f1f8e9; }
.confirmation-gate-body { margin-bottom: 8px; }
.confirm-btn { padding: 8px 16px; border: none; border-radius: 6px; background: #2e7d32; color: #fff; cursor: pointer; font-size: 14px; }
.confirm-btn:hover { background: #1b5e20; }
.prep-progress-details summary { cursor: pointer; font-size: 13px; color: #555; }
```

- [ ] **Step 6: 手工烟测（起 web console 验证 SSE 流程）**

Run（后台）: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\smoke.ps1` 或手工：
```bash
$env:Path = ".\.venv\Scripts;$env:Path"
python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766 *>&1 | Tee-Object -FilePath web-server.log
```
然后浏览器开 `http://127.0.0.1:8766`，输入"分析今天半导体板块热点"，验证：进度条可折叠 → data_report 气泡 → 确认按钮 → 点击后自动续流圆桌 → verdict。截图保存到 `docs/research/` 备用。

- [ ] **Step 7: Commit**

```bash
git add src/advanced_trading_agent/web/static/console.js src/advanced_trading_agent/web/static/app.css
git commit -m "feat(web): 数据准备报告气泡 + 确认 gate + 续流 + 可折叠进度条"
```

---

## Task 7: 文档收尾 + 全量回归

**Files:**
- Modify: `CHANGELOG.md`
- Modify: `harness/AGENT_CONTEXT.md`
- Modify: `README.md`（如提及数据准备流程）

- [ ] **Step 1: CHANGELOG 追加**

在 `CHANGELOG.md` 的 `## [Unreleased]` → `### Added` 追加：

```markdown
- **feat(data+web): 数据准备 ReAct Agent + 手动确认 Gate (spec 2026-08-06)**
  - DataPrep React agent (方案 A): LLM 只调白名单确定性工具 (check_cache_readiness /
    check_data_health / trigger_data_collection / get_coverage_report), 输出
    DataPrepReport (ready/degraded/insufficient) 准备就绪报告
  - 确认 gate: `confirmation_requested` SSE 事件 → 前端内联确认按钮 →
    `POST /api/v1/roundtable/confirm` (幂等) → session_token 续流跑 GraphFlow 圆桌
  - System Agent 路由: 意图→数据域依赖表驱动数据准备检查范围
  - 可折叠实时进度条 + 报告气泡 + 错误卡片
  - **ADR-0019**: LLM/圆桌失败一律直接报错 (修订 ADR-0018 fallback 约定)
```

`### Fixed` 不动（本计划不改 bug）。

- [ ] **Step 2: AGENT_CONTEXT.md 同步**

更新 `harness/AGENT_CONTEXT.md`：
- §4 关键文件表加 `agents/data_prep_agent.py` + `tool_nodes/data_prep_tools.py`
- §7.4 圆桌段落：fallback 描述改为"失败 → 直接报错 (ADR-0019)"
- §6 当前状态加一条 2026-08-06 数据准备 ReAct + 确认 gate

- [ ] **Step 3: 全量回归**

Run: `.venv\Scripts\python.exe -m pytest -m "not live and not network and not e2e and not slow" -q --tb=line 2>&1 | tail -6`
Expected: 无新增失败（已知 base 上 2 个 flaky：`test_freshness_read_only` / `test_resolve_starts_background_once`）

Run: `.venv\Scripts\ruff.exe check .`
Expected: All checks passed!（若 pre-existing 残留错误，只保证本次改动文件干净）

- [ ] **Step 4: Commit**

```bash
git add CHANGELOG.md harness/AGENT_CONTEXT.md README.md
git commit -m "docs: 数据准备 ReAct + 确认 gate + ADR-0019 变更记录"
```

---

## Self-Review 对照

| Spec 需求 | 对应任务 |
|-----------|----------|
| DataAgent 真实 ReAct agent（方案 A） | Task 2 + 3 |
| 采集完成 → 自然语言"准备就绪"报告 | Task 3 (DataPrepReport.summary) + Task 4 (data_report SSE) + Task 6 (气泡) |
| 可折叠实时进度条 | Task 6（包 details 容器） |
| 手动确认 → 自动续流进圆桌 | Task 4 (session_token) + Task 6 (确认按钮/续流) |
| 数据不足 → 用户可"重新采集" | Task 4 (insufficient 分支, 前端提示) + Task 5 (依赖表) |
| 后续提问 System Agent 检查补充数据 | Task 5 (数据依赖表驱动 domains) |
| LLM/圆桌失败直接报错 | Task 1 (ADR-0019 + raise) |
| specs.py 6 段注册 | Task 3 Step 5 |
| 不变量：采集确定性/不补造/硬风控不动 | Task 2 白名单设计 + Task 3 boundary_rules |
| ADR + CHANGELOG + AGENT_CONTEXT | Task 1 Step 1 + Task 7 |

## 风险与回滚

- **Task 1 影响面最大**：`_build_fallback_result` 可能有未 grep 到的调用方，Step 6 的 grep 必须执行；若 e2e/烟测依赖 fallback 语义，回滚 = revert Task 1 commit。
- **Task 4 SSE 拆分**：run_roundtable 是长函数，改动集中在 market_hotspot 分支；用 monkeypatch 测试隔离网络，避免 CI 依赖真实采集。
- **前端无单测框架**：Task 6 靠手工烟测 + 现有 console.js 模式；风险在事件字段名不一致（后端 SSE 字段要与 console.js case 完全对齐）。
