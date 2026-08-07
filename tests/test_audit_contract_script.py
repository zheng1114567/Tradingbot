"""Tests for scripts/audit_frontend_backend_contract.py endpoint extraction.

Regression (2026-08-08): 脚本只认 fetch('literal') / fetch(`template`),
漏掉 fetch(CONSTANT) 和 fetch(`${CONSTANT}/...`) 形式 → audit/confirm 端点
被误报 unused, 契约审计形同虚设。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.audit_frontend_backend_contract import (
    extract_js_endpoints,
    extract_py_routes,
)


@pytest.fixture()
def js_dir(tmp_path: Path) -> Path:
    d = tmp_path / "static"
    d.mkdir()
    return d


def _write(js_dir: Path, name: str, content: str) -> None:
    (js_dir / name).write_text(content, encoding="utf-8")


def test_fetch_constant_is_detected(js_dir, monkeypatch):
    """fetch(CONSTANT) — 常量同文件定义 — 必须被识别."""
    _write(
        js_dir,
        "roundtable-flow.js",
        "const AUDIT_ENDPOINT = '/api/v1/roundtable/audit';\n"
        "fetch(AUDIT_ENDPOINT, { method: 'GET' });\n",
    )
    monkeypatch.setattr("scripts.audit_frontend_backend_contract.JS_DIR", js_dir)
    eps = extract_js_endpoints()
    assert "/api/v1/roundtable/audit" in eps


def test_fetch_template_constant_is_detected(js_dir, monkeypatch):
    """fetch(`${CONV_ENDPOINT}/${id}`) — 常量 + 路径参数模板串 — 必须被识别."""
    _write(
        js_dir,
        "sidebar.js",
        "const CONV_ENDPOINT = '/api/v1/roundtable/conversations';\n"
        "apiFetch(`${CONV_ENDPOINT}/${encodeURIComponent(convId)}`);\n",
    )
    monkeypatch.setattr("scripts.audit_frontend_backend_contract.JS_DIR", js_dir)
    eps = extract_js_endpoints()
    assert "/api/v1/roundtable/conversations" in eps


def test_connect_sse_constant_is_detected(js_dir, monkeypatch):
    """connectSSE(CONSTANT) — SSE 常量 — 必须被识别."""
    _write(
        js_dir,
        "scan-progress.js",
        "const SCAN_STREAM_ENDPOINT = '/api/v1/scan/stream';\n"
        "connectSSE(SCAN_STREAM_ENDPOINT);\n",
    )
    monkeypatch.setattr("scripts.audit_frontend_backend_contract.JS_DIR", js_dir)
    eps = extract_js_endpoints()
    assert "/api/v1/scan/stream" in eps


def test_query_string_stripped(js_dir, monkeypatch):
    """fetch('/api/v1/data/health?trade_date=X') — 查询串必须剥离."""
    _write(
        js_dir,
        "main.js",
        "fetch('/api/v1/data/health?trade_date=2026-08-07');\n",
    )
    monkeypatch.setattr("scripts.audit_frontend_backend_contract.JS_DIR", js_dir)
    eps = extract_js_endpoints()
    assert "/api/v1/data/health" in eps


def test_route_extraction_includes_router_prefix():
    """extract_py_routes 必须把 router prefix 拼进路径."""
    routes = extract_py_routes()
    assert "/api/v1/system/llm-config" in routes
    assert "/api/v1/roundtable/confirm" in routes


def test_prefix_match_resolves_param_route():
    """JS 父路径 /conversations 匹配 Python /conversations/{id} (前缀对齐)."""
    from scripts.audit_frontend_backend_contract import _normalize_path

    assert _normalize_path("/api/v1/roundtable/conversations") == (
        "/api/v1/roundtable/conversations"
    )
    assert _normalize_path("/api/v1/roundtable/conversations/{conversation_id}") == (
        "/api/v1/roundtable/conversations/{id}"
    )
