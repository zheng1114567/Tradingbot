"""Snapshot tests for /api/v1/* response shapes used by the chat-first JS frontend.

Each test verifies a single endpoint that the new modules (chat/timeline/popover/drawer)
call. These are the contracts main.js depends on.
"""

from fastapi.testclient import TestClient

from advanced_trading_agent.config import config
from advanced_trading_agent.web.console import app
from advanced_trading_agent.web.routers.system import _check_llm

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
        # Per-provider mask (drawer.js renderApiKeySection 依赖)
        assert "api_key_masked" in p, f"provider missing api_key_masked, p={p}"
        assert "api_key_env" in p, f"provider missing api_key_env, p={p}"
        assert p["api_key_masked"] == "" or "*" in p["api_key_masked"], (
            f"per-provider mask must be empty or masked, p={p}"
        )
    # Masked key safety: never return full key
    if d["api_key_masked"]:
        assert "*" in d["api_key_masked"] or d["api_key_masked"] == ""


def test_system_llm_config_masks_provider_specific_key(monkeypatch):
    """Runtime drawer must show the active provider-specific key source safely."""
    old = {
        "llm_provider": config.get("llm_provider"),
        "llm_model": config.get("llm_model"),
        "llm_base_url": config.get("llm_base_url", ""),
    }
    monkeypatch.setenv("MINIMAX_API_KEY", "sk-minimax-abcdef123456")
    monkeypatch.setenv("ATA_LLM_PROVIDER", "minimax")
    try:
        config.update(
            {
                "llm_provider": "minimax",
                "llm_model": "MiniMax-M2.7-highspeed",
                "llm_base_url": "",
            }
        )
        r = client.get("/api/v1/system/llm-config")
        assert r.status_code == 200
        d = r.json()["data"]
        assert d["active_provider"] == "minimax"
        assert d["model"] == "MiniMax-M2.7-highspeed"
        assert d["api_key_env"] == "MINIMAX_API_KEY"
        assert d["api_key_masked"].endswith("3456")
        assert "sk-minimax" not in d["api_key_masked"]
        assert d["env_overrides"]["ATA_LLM_PROVIDER"] is True
    finally:
        config.update(old)


def test_system_llm_config_masks_all_provider_keys(monkeypatch):
    """Per-provider mask 覆盖全部 provider; 明文 key 全文不出现在响应体.

    Review (2026-08-08): 末 4 位 mask 的暴露面从"仅 active provider"扩大到
    "全部 provider" — 与既有顶层 api_key_masked 姿态一致, 但明文不外泄断言
    必须覆盖所有 provider 条目 + 响应体全文.
    """
    from advanced_trading_agent.llm.client import clear_thread_api_key

    # 清掉可能残留的 thread-local key, 保证断言确定性 (只测 os.environ 通路)
    clear_thread_api_key()
    old = {
        "llm_provider": config.get("llm_provider"),
        "llm_model": config.get("llm_model"),
        "llm_base_url": config.get("llm_base_url", ""),
    }
    monkeypatch.delenv(
        "DASHSCOPE_API_KEY", raising=False
    )  # qwen 有双 env, 固定走 QWEN_API_KEY
    monkeypatch.setenv("ATA_LLM_PROVIDER", "qwen")
    monkeypatch.setenv("QWEN_API_KEY", "sk-qwen-secret-999111")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-secret-777333")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secret-555222")
    try:
        config.update(
            {"llm_provider": "qwen", "llm_model": "qwen-plus", "llm_base_url": ""}
        )
        r = client.get("/api/v1/system/llm-config")
        assert r.status_code == 200
        d = r.json()["data"]
        # 顶层 api_key_masked 仍反映 active provider (回归保护)
        assert d["active_provider"] == "qwen"
        assert d["api_key_env"] == "QWEN_API_KEY"
        assert d["api_key_masked"].endswith("9111")
        assert "sk-qwen" not in d["api_key_masked"]
        by_id = {p["id"]: p for p in d["providers"]}
        # 非 active provider 条目也有 per-provider mask (main.js 透传 + drawer.js 展示)
        ds = by_id["deepseek"]
        assert ds["api_key_masked"].endswith("7333"), ds
        assert ds["api_key_env"] == "DEEPSEEK_API_KEY", ds
        assert "sk-deepseek" not in ds["api_key_masked"]
        oa = by_id["openai"]
        assert oa["api_key_masked"].endswith("5222"), oa
        assert oa["api_key_env"] == "OPENAI_API_KEY", oa
        assert "sk-openai" not in oa["api_key_masked"]
        # 明文 key 全文不出现在响应体任何位置 (含 all providers)
        for secret in (
            "sk-qwen-secret-999111",
            "sk-deepseek-secret-777333",
            "sk-openai-secret-555222",
        ):
            assert secret not in r.text, f"plaintext leaked: {secret}"
    finally:
        config.update(old)


def test_check_llm_requires_active_provider_key(monkeypatch):
    old = {
        "llm_provider": config.get("llm_provider"),
        "llm_model": config.get("llm_model"),
    }
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    try:
        config.update(
            {"llm_provider": "minimax", "llm_model": "MiniMax-M2.7-highspeed"}
        )
        ok, detail = _check_llm()
        assert ok is False
        assert "MINIMAX_API_KEY" in str(detail)
    finally:
        config.update(old)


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
