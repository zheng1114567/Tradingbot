"""Memory full-text summary behavior.

The public seam is the summarizer module plus the FastAPI memory route.  The
LLM path is intentionally fail-fast: no API key means no silent deterministic
fallback unless the caller explicitly opts into offline summaries.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from advanced_trading_agent.agents.memory_agent import MemoryStore
from advanced_trading_agent.agents.memory_summarizer import (
    list_summaries,
    summarize_recent,
)
from advanced_trading_agent.config import config
from advanced_trading_agent.web.console import app

client = TestClient(app)


def _seed_conversation(path: str) -> None:
    MemoryStore(path=path).store_conversation(
        question="半导体为什么强",
        answer="资金流入和政策催化。",
        trade_date="2026-08-07",
        target_type="sector",
        target="半导体",
        conversation_id="conv-a",
    )


def test_summarize_recent_writes_explicit_offline_summary(tmp_path):
    path = str(tmp_path / "memory.jsonl")
    _seed_conversation(path)

    items = summarize_recent(None, max_groups=5, memory_path=path)

    assert len(items) == 1
    assert items[0]["kind"] == "summary"
    assert items[0]["used_llm"] is False
    assert items[0]["entry_count"] == 1
    assert list_summaries(path)[0]["summary"]


def test_memory_summarize_api_requires_llm_by_default(tmp_path):
    old_path = config.get("memory_path")
    config.update({"memory_path": str(tmp_path / "memory.jsonl")})
    try:
        _seed_conversation(str(tmp_path / "memory.jsonl"))

        response = client.post("/api/v1/memory/summarize")

        assert response.status_code == 503
        body = response.json()
        assert body["ok"] is False
        assert body["error"]["code"] == "E_SERVICE_UNAVAILABLE"
        assert "LLM" in body["error"]["message"]
    finally:
        config.update({"memory_path": old_path})


def test_memory_summarize_api_allows_explicit_offline_mode(tmp_path):
    old_path = config.get("memory_path")
    config.update({"memory_path": str(tmp_path / "memory.jsonl")})
    try:
        _seed_conversation(str(tmp_path / "memory.jsonl"))

        response = client.post("/api/v1/memory/summarize?use_llm=false&max_groups=3")

        assert response.status_code == 200
        data = response.json()["data"]
        assert data["count"] == 1
        assert data["used_llm"] is False

        listed = client.get("/api/v1/memory/summaries").json()["data"]
        assert listed["count"] == 1
        assert listed["items"][0]["summary"]
    finally:
        config.update({"memory_path": old_path})
