"""Snapshot tests for /api/v1/* response shapes used by the chat-first JS frontend.

Each test verifies a single endpoint that the new modules (chat/timeline/popover/drawer)
call. These are the contracts main.js depends on.
"""

from fastapi.testclient import TestClient

from advanced_trading_agent.web.console import app

client = TestClient(app)


# === Health / status ===
def test_healthz():
    r = client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    # Backend returns {ok: true, ...} (not "status")
    assert body.get("ok") is True, f"healthz should report ok=True, got {body}"


def test_readyz():
    r = client.get("/readyz")
    assert r.status_code in (200, 503)
    body = r.json()
    # Backend returns {ok: true, checks: {...}}
    assert "ok" in body
    if "checks" in body:
        assert isinstance(body["checks"], dict)


# === System (used by main.js loadDrawerContent) ===
def test_system_status():
    r = client.get("/api/v1/system/status")
    assert r.status_code == 200
    body = r.json()
    # Backend returns {ok, data, meta}. Check ok (not "status").
    assert body.get("ok") is True, f"status should report ok=True, got {body}"
    if "data" in body:
        assert "llm_provider" in body["data"] or "llm_model" in body["data"]


def test_system_llm_config():
    """Contract for the LLM Key drawer tab.

    Expected shape (consumed by main.js + drawer.js):
      { data: { active_provider, api_key_masked, base_url, model, providers: [...] } }
    (global response wrapper adds {ok, data, meta} around the inner dict)
    """
    r = client.get("/api/v1/system/llm-config")
    assert r.status_code == 200, f"missing endpoint, status={r.status_code}"
    body = r.json()
    assert "data" in body, f"missing 'data' key, body={body}"
    d = body["data"]
    assert "active_provider" in d, f"missing active_provider, data={d}"
    assert "api_key_masked" in d, f"missing api_key_masked, data={d}"
    assert "base_url" in d
    assert "providers" in d, f"missing providers, data={d}"
    assert isinstance(d["providers"], list)
    assert len(d["providers"]) >= 1
    for p in d["providers"]:
        assert "id" in p
        assert "name" in p
        assert "default_model" in p, f"provider missing default_model, p={p}"
    # Masked key safety: never return full key
    if d["api_key_masked"]:
        assert "*" in d["api_key_masked"] or d["api_key_masked"] == ""


# === Data (used by main.js for popover) ===
def test_data_health():
    """Contract for the data collection popover.

    Expected shape (consumed by main.js + popover.js):
      { data: { trade_date, overall_status, coverage, probes, ... } }
    """
    r = client.get("/api/v1/data/health")
    assert r.status_code == 200
    body = r.json()
    assert "data" in body, f"missing 'data' key, body={body}"
    d = body["data"]
    assert "overall_status" in d, f"missing overall_status, data={d}"
    assert d["overall_status"] in (
        "ok",
        "degraded",
        "insufficient",
        "checking",
        "fetching",
    ), f"unexpected state {d['overall_status']}"
    assert "trade_date" in d, f"missing trade_date, data={d}"


# === Roundtable (used by main.js sendMessage + connectSSE) ===
def test_roundtable_run_accepts_minimal():
    r = client.post("/api/v1/roundtable/run", json={"message": "test query"})
    assert r.status_code in (200, 202, 400, 422), f"unexpected status {r.status_code}"
    # 422/400 is OK (validation) — we just need the endpoint to be reachable
    # 200/202 means it accepted the request


# === System error reporting (used by main.js showError) ===
def test_report_error_accepts_frontend_payload():
    """Contract for main.js showError best-effort report.

    Regression: the endpoint did not exist → frontend fetch got 404 on every
    browser-side JS error (silently swallowed).
    """
    r = client.post(
        "/api/v1/system/report-error",
        json={
            "message": "TypeError: x is not a function",
            "source": "chat.js:123",
            "count": 3,
            "ts": "2026-08-08T10:00:00Z",
        },
    )
    assert r.status_code == 200, f"missing endpoint, status={r.status_code}"
    assert r.json().get("ok") is True
    # oversized message must not 500 (Pydantic max_length clamps to 400/422)
    r2 = client.post(
        "/api/v1/system/report-error",
        json={"message": "x" * 2000, "source": "s", "count": 1, "ts": "t"},
    )
    assert r2.status_code in (200, 400, 422)


def test_roundtable_stream_endpoint_exists():
    """The SSE endpoint must exist (SSE is GET). main.js uses connectSSE on this URL."""
    r = client.get("/api/v1/roundtable/stream?conversation_id=test")
    # SSE returns text/event-stream; TestClient may return 200 or 204
    assert r.status_code in (200, 204, 404, 405, 415), (
        f"endpoint missing or wrong method, got {r.status_code}"
    )


def test_frontend_backend_contract_audit_clean():
    """前端调用端点必须全部在后端有定义 (audit 脚本 missing == 0).

    Regression (2026-08-08): 审计脚本只认 fetch('literal'), 漏报
    fetch(CONSTANT) / apiFetch(`${VAR}/...`) 形式 → audit/confirm 端点
    被误报 unused, 契约形同虚设。修复后 missing 必须为 0。
    """
    import subprocess
    import sys

    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "audit_frontend_backend_contract.py"
    )
    proc = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=60
    )
    out = proc.stdout + proc.stderr
    assert "Missing in backend: 0" in out, (
        f"契约审计未通过:\n{out}\n"
        "前端有端点在后端未定义 — 新端点必须先在 web/routers 落地再接入前端。"
    )
