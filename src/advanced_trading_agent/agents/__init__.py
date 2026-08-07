"""
Agent 模块初始化 — 重写版

Note: agent factories are lazy-imported to break a circular chain:
  tool_nodes.registry → backtest_tools → backtest.review → agents.memory_agent
  → agents.__init__ → tool_nodes.registry
"""

from typing import Any


def __getattr__(name: str) -> Any:
    """Lazy factory resolution to break circular imports."""
    _LAZY: dict[str, str] = {
        "create_memory_agent": ".memory_agent",
    }
    if name in _LAZY:
        import importlib

        module = importlib.import_module(_LAZY[name], __package__)
        return getattr(module, name)
    msg = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(msg)


__all__ = ["create_memory_agent"]
