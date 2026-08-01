"""Tests for the new health/ready/metrics endpoints + request_id middleware.

Covers:
- /healthz: always 200, no auth, no rate limit
- /readyz: returns 200/503 with per-check breakdown
- /api/v1/system/metrics: Prometheus exposition format
- X-Request-Id propagation

Run with:
    pytest tests/test_health_metrics.py -v
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


# ============================================================
# Fixtures
# ============================================================


@pytest.fixture
def client() -> TestClient:
    from advanced_trading_agent.web.console import app  # noqa: WPS433

    return TestClient(app)


@pytest.fixture
def client_no_token() -> TestClient:
    from advanced_trading_agent.web.console import app  # noqa: WPS433

    return TestClient(app)


# ============================================================
# /healthz
# ============================================================


def test_healthz_returns_200(client_no_token: TestClient) -> None:
    r = client_no_token.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body == {"ok": True}


def test_healthz_no_auth_required(client_no_token: TestClient) -> None:
    """No Authorization header → still 200."""
    r = client_no_token.get("/healthz")
    assert r.status_code == 200


def test_healthz_no_request_id_required(client_no_token: TestClient) -> None:
    """Header is optional; absent is fine."""
    r = client_no_token.get("/healthz")
    assert r.status_code == 200


# ============================================================
# /readyz
# ============================================================


def test_readyz_returns_200_when_all_ok(client: TestClient) -> None:
    r = client.get("/readyz")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "memory" in body["checks"]
    assert "cache" in body["checks"]
    assert "llm" in body["checks"]


def test_readyz_check_shape(client: TestClient) -> None:
    """Each check must be a dict with 'ok' (bool) and 'detail' (str|None)."""
    r = client.get("/readyz")
    body = r.json()
    for name, check in body["checks"].items():
        assert "ok" in check, f"check {name} missing 'ok'"
        assert isinstance(check["ok"], bool)
        assert "detail" in check, f"check {name} missing 'detail'"


def test_readyz_no_auth_required(client_no_token: TestClient) -> None:
    r = client_no_token.get("/readyz")
    assert r.status_code in (200, 503)


# ============================================================
# /api/v1/system/metrics
# ============================================================


def test_metrics_prometheus_format(client: TestClient) -> None:
    """v7: 不再要求 auth header → 200 + text/plain + Prometheus exposition."""
    r = client.get("/api/v1/system/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    # Prometheus exposition: at least one HELP/TYPE block
    assert "# HELP" in r.text
    assert "# TYPE" in r.text
    # Known metric series we documented
    assert "process_start_time_seconds" in r.text


def test_metrics_records_http_requests(client: TestClient) -> None:
    """Hitting /healthz should bump http_requests_total counter."""
    # Clear by hitting once and checking
    client.get("/healthz")
    r = client.get("/api/v1/system/metrics")
    assert 'http_requests_total{path="/healthz"' in r.text


# ============================================================
# request_id middleware
# ============================================================


def test_request_id_generated_when_absent(client: TestClient) -> None:
    r = client.get("/healthz")
    rid = r.headers.get("X-Request-Id") or r.headers.get("x-request-id")
    assert rid is not None
    assert rid.startswith("req_")


def test_request_id_propagated_when_provided(client: TestClient) -> None:
    custom = "req_my_custom_id_42"
    r = client.get("/healthz", headers={"X-Request-Id": custom})
    returned = r.headers.get("X-Request-Id") or r.headers.get("x-request-id")
    assert returned == custom


def test_request_id_format(client_no_token: TestClient) -> None:
    """Generated IDs follow req_xxxxxxxxxxxx (12 hex chars)."""
    r = client_no_token.get("/healthz")
    rid = r.headers.get("X-Request-Id") or r.headers.get("x-request-id")
    assert rid is not None
    assert rid.startswith("req_")
    suffix = rid[4:]
    assert len(suffix) == 12
    int(suffix, 16)  # must be valid hex
