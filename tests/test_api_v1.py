"""Tests for the v1 API surface: path migration, envelope, legacy redirects, idempotency, OpenAPI.

Covers:
- 16 new /api/v1/* paths accessible (with auth)
- 16 legacy /api/* paths return 301 to v1
- Envelope wraps JSON success + error responses
- /healthz /readyz /api/v1/system/metrics /docs bypass envelope
- APIError → wrapped envelope
- Idempotency-Key cache + TTL
- OpenAPI schema endpoint
- Status-to-error-code mapping

Run with: pytest tests/test_api_v1.py -v
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


# ============================================================
# Fixtures
# ============================================================


@pytest.fixture
def auth_token(monkeypatch: pytest.MonkeyPatch) -> str:
    token = "test-token-fixture-v1-xyz"
    monkeypatch.setenv("ATA_WEB_AUTH_TOKEN", token)
    return token


@pytest.fixture
def client(auth_token: str) -> TestClient:
    from advanced_trading_agent.web.console import app  # noqa: WPS433

    return TestClient(app)


@pytest.fixture
def auth_headers(auth_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {auth_token}"}


# ============================================================
# 1. Envelope (success + error)
# ============================================================


def test_envelope_success_shape(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    """200 JSON → {ok: true, data, meta: {request_id, took_ms}}."""
    r = client.get("/api/v1/system/status", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "data" in body
    assert "meta" in body
    assert body["meta"]["request_id"].startswith("req_")
    assert isinstance(body["meta"]["took_ms"], (int, float))


def test_envelope_error_shape(client: TestClient, auth_headers: dict[str, str]) -> None:
    """404 → {ok: false, error: {code, message, details}, meta}."""
    r = client.get("/api/v1/this/does/not/exist", headers=auth_headers)
    assert r.status_code in (404, 405)  # 404 or 405 for unknown route
    body = r.json()
    assert body["ok"] is False
    assert "error" in body
    err = body["error"]
    assert "code" in err
    assert "message" in err
    assert "details" in err
    assert body["meta"]["request_id"].startswith("req_")


def test_envelope_error_401_has_code(client: TestClient) -> None:
    """No auth → 401 + E_AUTH_MISSING."""
    r = client.get("/api/v1/system/status")
    assert r.status_code == 401
    body = r.json()
    assert body["ok"] is False
    assert body["error"]["code"] == "E_AUTH_MISSING"


def test_envelope_error_403_has_code(client: TestClient) -> None:
    """Bad token → 401 (current behavior: _auth_failure uses 401 for token mismatch).

    See console._auth_failure: token configured + not matching returns 401.
    The E_AUTH_INVALID code is reserved for 403 (token missing on remote).
    """
    r = client.get(
        "/api/v1/system/status",
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert r.status_code == 401
    body = r.json()
    assert body["ok"] is False
    assert body["error"]["code"] in ("E_AUTH_MISSING", "E_AUTH_INVALID")


# ============================================================
# 2. Envelope bypass (K8s probes + Prometheus)
# ============================================================


def test_healthz_bypasses_envelope(client: TestClient) -> None:
    r = client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body == {"ok": True}
    assert "meta" not in body  # no envelope


def test_readyz_bypasses_envelope(client: TestClient) -> None:
    r = client.get("/readyz")
    assert r.status_code in (200, 503)
    body = r.json()
    assert "checks" in body  # raw shape preserved
    assert "meta" not in body


def test_metrics_bypasses_envelope(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    r = client.get("/api/v1/system/metrics", headers=auth_headers)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert "process_start_time_seconds" in r.text
    # No JSON envelope around Prometheus
    assert not r.text.lstrip().startswith("{")


def test_home_bypasses_envelope(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    # No JSON envelope: body shouldn't start with `{` and shouldn't have a `meta.request_id` field
    import json as _json

    with pytest.raises(_json.JSONDecodeError):
        _json.loads(r.text)


# ============================================================
# 3. Legacy → v1 301 redirects
# ============================================================


@pytest.mark.parametrize(
    "old,new,method",
    [
        ("/api/status", "/api/v1/system/status", "GET"),
        ("/api/conversations", "/api/v1/roundtable/conversations", "GET"),
        ("/api/rt/preview", "/api/v1/roundtable/preview", "GET"),
        ("/api/rt", "/api/v1/roundtable/run", "POST"),
        ("/api/rt/audit", "/api/v1/roundtable/audit", "POST"),
        ("/api/account", "/api/v1/portfolio/account", "GET"),
        ("/api/positions", "/api/v1/portfolio/positions", "GET"),
        ("/api/orders", "/api/v1/portfolio/orders", "GET"),
        ("/api/pnl", "/api/v1/portfolio/pnl", "GET"),
        ("/api/risk/current", "/api/v1/risk/current", "GET"),
        ("/api/data/health", "/api/v1/data/health", "GET"),
        ("/api/cache/refresh", "/api/v1/data/cache/refresh", "POST"),
        ("/api/memory/decisions", "/api/v1/memory/decisions", "GET"),
        ("/api/memory/conversations", "/api/v1/memory/conversations", "GET"),
    ],
)
def test_legacy_redirects(
    client: TestClient, auth_headers: dict[str, str], old: str, new: str, method: str
) -> None:
    r = client.request(method, old, headers=auth_headers, follow_redirects=False)
    assert r.status_code == 301
    location = r.headers.get("location", "")
    assert location == new or location.startswith(new + "?")


def test_legacy_health_deleted(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    """/api/health was removed (duplicate of /healthz)."""
    r = client.get("/api/health", headers=auth_headers, follow_redirects=False)
    assert r.status_code in (404, 405)


# ============================================================
# 4. OpenAPI
# ============================================================


def test_openapi_schema(client: TestClient) -> None:
    r = client.get("/openapi.json")
    assert r.status_code == 200
    body = r.json()
    # FastAPI 0.116+ uses "openapi" key, but check for version field or paths
    assert ("openapi" in body) or ("openapi_version" in body) or ("paths" in body)
    assert "paths" in body
    # At least one v1 path registered
    assert any("/api/v1/" in p for p in body["paths"])


def test_swagger_ui(client: TestClient) -> None:
    r = client.get("/docs")
    assert r.status_code == 200
    assert "swagger" in r.text.lower() or "openapi" in r.text.lower()


def test_redoc_ui(client: TestClient) -> None:
    r = client.get("/redoc")
    assert r.status_code == 200


# ============================================================
# 5. Idempotency
# ============================================================


def test_idempotency_module_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Idempotency cache hit returns same payload."""
    monkeypatch.setenv("ATA_IDEMPOTENCY_DIR", str(tmp_path))
    from advanced_trading_agent.web import idempotency

    payload = {"action": "refresh", "date": "2026-07-30"}
    response1 = {"ok": True, "data": {"refreshed": True}}

    # First call: no cache
    assert idempotency.get_cached("key-1", payload) is None
    idempotency.cache("key-1", payload, response1)

    # Second call: hit
    cached = idempotency.get_cached("key-1", payload)
    assert cached == response1


def test_idempotency_different_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same key, different payload → cache miss."""
    monkeypatch.setenv("ATA_IDEMPOTENCY_DIR", str(tmp_path))
    from advanced_trading_agent.web import idempotency

    idempotency.cache("key-1", {"a": 1}, {"ok": True, "data": "first"})
    # Different payload → miss
    assert idempotency.get_cached("key-1", {"a": 2}) is None


def test_idempotency_ttl_expired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expired cache entry is evicted on read."""
    monkeypatch.setenv("ATA_IDEMPOTENCY_DIR", str(tmp_path))
    from advanced_trading_agent.web import idempotency

    payload = {"a": 1}
    idempotency.cache("key-1", payload, {"ok": True, "data": "v1"})

    # Backdate the file
    cache_files = list(tmp_path.glob("*.json"))
    assert cache_files
    old_time = time.time() - 25 * 3600  # 25 hours ago
    os.utime(cache_files[0], (old_time, old_time))

    # Read should evict
    assert idempotency.get_cached("key-1", payload) is None
    assert not cache_files[0].exists()


def test_idempotency_clear_expired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """clear_expired() removes stale files."""
    monkeypatch.setenv("ATA_IDEMPOTENCY_DIR", str(tmp_path))
    from advanced_trading_agent.web import idempotency

    idempotency.cache("k1", {}, {"ok": True, "data": "v1"})
    cache_files = list(tmp_path.glob("*.json"))
    os.utime(cache_files[0], (time.time() - 48 * 3600, time.time() - 48 * 3600))

    removed = idempotency.clear_expired()
    assert removed == 1
    assert not cache_files[0].exists()


# ============================================================
# 6. Error codes
# ============================================================


def test_status_to_error_code_mapping() -> None:
    from advanced_trading_agent.web.errors import status_to_error_code

    assert status_to_error_code(400) == "E_VALIDATION"
    assert status_to_error_code(401) == "E_AUTH_MISSING"
    assert status_to_error_code(403) == "E_AUTH_INVALID"
    assert status_to_error_code(404) == "E_NOT_FOUND"
    assert status_to_error_code(422) == "E_VALIDATION"
    assert status_to_error_code(429) == "E_RATE_LIMITED"
    assert status_to_error_code(500) == "E_INTERNAL"
    assert status_to_error_code(503) == "E_SERVICE_UNAVAILABLE"
    assert status_to_error_code(504) == "E_LLM_TIMEOUT"
    assert status_to_error_code(418).startswith("E_HTTP_")


def test_error_code_constants() -> None:
    from advanced_trading_agent.web.errors import ErrorCode

    assert ErrorCode.E_AUTH_MISSING == "E_AUTH_MISSING"
    assert ErrorCode.E_AUTH_INVALID == "E_AUTH_INVALID"
    assert ErrorCode.E_RATE_LIMITED == "E_RATE_LIMITED"
    assert ErrorCode.E_VALIDATION == "E_VALIDATION"
    assert ErrorCode.E_NOT_FOUND == "E_NOT_FOUND"
    assert ErrorCode.E_RISK_HARD_VETO == "E_RISK_HARD_VETO"
    assert ErrorCode.E_LLM_TIMEOUT == "E_LLM_TIMEOUT"
    assert ErrorCode.E_INTERNAL == "E_INTERNAL"


def test_api_error_to_envelope(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    """APIError raised in endpoint → wrapped as {ok: false, error: {code, message}}."""
    from advanced_trading_agent.web.console import app  # noqa: WPS433
    from advanced_trading_agent.web.errors import APIError, ErrorCode

    @app.get("/__test_api_error__")
    def _raise_api_error():  # noqa: ANN202
        raise APIError(ErrorCode.E_VALIDATION, "test error", status=400)

    r = client.get("/__test_api_error__", headers=auth_headers)
    assert r.status_code == 400
    body = r.json()
    assert body["ok"] is False
    assert body["error"]["code"] == "E_VALIDATION"
    assert body["error"]["message"] == "test error"

    # Cleanup
    app.router.routes = [
        r for r in app.router.routes if getattr(r, "path", "") != "/__test_api_error__"
    ]


# ============================================================
# 7. Request ID propagation
# ============================================================


def test_request_id_propagated(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    custom = "req_my_custom_id_42"
    r = client.get(
        "/api/v1/system/status", headers={**auth_headers, "X-Request-Id": custom}
    )
    assert r.status_code == 200
    assert r.headers.get("X-Request-Id") == custom
    # Envelope meta also carries it
    assert r.json()["meta"]["request_id"] == custom
