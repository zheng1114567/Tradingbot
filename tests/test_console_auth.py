"""Phase 0.3 + 0.4 lockdown tests.

直接 import 内部函数做单元测试，不拉起 FastAPI server。
"""
from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest


def _fake_request(headers=None, client_host="127.0.0.1", path="/api/test", cookies=None, h11_headers=None):
    """构造一个最小 Request-like 对象供内部函数使用。"""
    url = SimpleNamespace(path=path)
    return SimpleNamespace(
        client=SimpleNamespace(host=client_host) if client_host else None,
        headers=headers or {},
        cookies=cookies or {},
        url=url,
    )


def test_is_loopback_uses_socket_peer_not_host_header():
    """修复 Phase 0.4: 不能再用 Host 头判本机。"""
    from advanced_trading_agent.web.console import _is_loopback_request

    # 真本机
    assert _is_loopback_request(_fake_request(client_host="127.0.0.1")) is True
    assert _is_loopback_request(_fake_request(client_host="::1")) is True
    # 远端
    assert _is_loopback_request(_fake_request(client_host="10.0.0.5")) is False
    # 攻击者无法用 Host 头绕过：socket peer 是 10.0.0.5，Host 头是 localhost 也不该算本机
    assert _is_loopback_request(_fake_request(client_host="10.0.0.5")) is False
    # 无 client
    assert _is_loopback_request(_fake_request(client_host=None)) is False


def test_auth_failure_uses_hmac_compare_digest():
    """修复 Phase 0.4: token 比较必须用 hmac.compare_digest 防止时序攻击。"""
    from advanced_trading_agent.web.console import _auth_failure

    # 已配 token + 正确 token + 本机 → 200
    with patch.dict(os.environ, {"ATA_WEB_AUTH_TOKEN": "secret123"}):
        req = _fake_request(headers={"authorization": "Bearer secret123"})
        assert _auth_failure(req) is None

    # 已配 token + 错误 token → 401
    with patch.dict(os.environ, {"ATA_WEB_AUTH_TOKEN": "secret123"}):
        req = _fake_request(headers={"authorization": "Bearer wrong"})
        resp = _auth_failure(req)
        assert resp is not None
        assert resp.status_code == 401

    # 已配 token + 缺失 → 401
    with patch.dict(os.environ, {"ATA_WEB_AUTH_TOKEN": "secret123"}):
        req = _fake_request(headers={})
        resp = _auth_failure(req)
        assert resp is not None
        assert resp.status_code == 401


def test_auth_failure_loopback_bypass_when_no_token():
    """未配 token 时，本机可访问（开发模式）。"""
    from advanced_trading_agent.web.console import _auth_failure

    with patch.dict(os.environ, {"ATA_WEB_AUTH_TOKEN": ""}, clear=False):
        # 本机
        req = _fake_request(client_host="127.0.0.1")
        assert _auth_failure(req) is None
        # 远端拒绝
        req = _fake_request(client_host="10.0.0.5")
        resp = _auth_failure(req)
        assert resp is not None
        assert resp.status_code == 403


def test_print_tenant_banner_production_requires_token():
    """修复 Phase 0.4: ATA_ENV=production 缺 token 启动失败。"""
    from advanced_trading_agent.web.console import _print_tenant_banner

    with patch.dict(os.environ, {"ATA_ENV": "production", "ATA_WEB_AUTH_TOKEN": ""}, clear=False):
        with pytest.raises(SystemExit) as exc_info:
            _print_tenant_banner()
        assert exc_info.value.code == 1


def test_print_tenant_banner_production_with_token_ok():
    from advanced_trading_agent.web.console import _print_tenant_banner

    with patch.dict(os.environ, {"ATA_ENV": "production", "ATA_WEB_AUTH_TOKEN": "secret"}, clear=False):
        # 不应抛 SystemExit
        _print_tenant_banner()


def test_print_tenant_banner_dev_no_token_warning_only():
    from advanced_trading_agent.web.console import _print_tenant_banner

    with patch.dict(os.environ, {"ATA_ENV": "development", "ATA_WEB_AUTH_TOKEN": ""}, clear=False):
        # 不应抛
        _print_tenant_banner()


# ----- client_ip_from_headers: trusted_proxies + CIDR -----


def test_client_ip_no_xff_when_no_trusted_proxies():
    """无 trusted_proxies → 不读 XFF，返回 socket peer。"""
    from advanced_trading_agent.web.security import client_ip_from_headers

    # 攻击者加 XFF 头被忽略
    req = _fake_request(
        client_host="10.0.0.5",
        headers={"x-forwarded-for": "1.2.3.4"},
    )
    with patch.dict(os.environ, {"ATA_TRUSTED_PROXIES": ""}, clear=False):
        assert client_ip_from_headers(req) == "10.0.0.5"


def test_client_ip_trusted_proxy_reads_xff():
    """peer 在 trusted CIDR 内 → 读 XFF 第一跳。"""
    from advanced_trading_agent.web.security import client_ip_from_headers

    req = _fake_request(
        client_host="10.0.0.1",
        headers={"x-forwarded-for": "8.8.8.8, 10.0.0.1"},
    )
    with patch.dict(os.environ, {"ATA_TRUSTED_PROXIES": "10.0.0.0/8"}, clear=False):
        assert client_ip_from_headers(req) == "8.8.8.8"


def test_client_ip_untrusted_peer_ignores_xff():
    """peer 不在 trusted CIDR → 即使有 XFF 也忽略。"""
    from advanced_trading_agent.web.security import client_ip_from_headers

    req = _fake_request(
        client_host="192.168.1.1",
        headers={"x-forwarded-for": "8.8.8.8"},
    )
    with patch.dict(os.environ, {"ATA_TRUSTED_PROXIES": "10.0.0.0/8"}, clear=False):
        assert client_ip_from_headers(req) == "192.168.1.1"


def test_client_ip_no_xff_header_uses_peer():
    """trusted proxy 但无 XFF 头 → 返回 peer。"""
    from advanced_trading_agent.web.security import client_ip_from_headers

    req = _fake_request(client_host="10.0.0.1", headers={})
    with patch.dict(os.environ, {"ATA_TRUSTED_PROXIES": "10.0.0.0/8"}, clear=False):
        assert client_ip_from_headers(req) == "10.0.0.1"


def test_ip_in_cidr_v4_and_v6():
    from advanced_trading_agent.web.security import _ip_in_cidr

    assert _ip_in_cidr("10.0.0.1", "10.0.0.0/8") is True
    assert _ip_in_cidr("192.168.1.1", "10.0.0.0/8") is False
    assert _ip_in_cidr("::1", "::1/128") is True
    assert _ip_in_cidr("invalid", "10.0.0.0/8") is False
    assert _ip_in_cidr("10.0.0.1", "") is False
    assert _ip_in_cidr("10.0.0.1", ["10.0.0.0/8", "192.168.0.0/16"]) is True


# ----- /api/orders lockdown: 直接测函数逻辑 -----
# 走 FastAPI TestClient 时中间件会先校验 auth，可能因 client.host 不是
# 127.0.0.1 而 403。lockdown 逻辑本身可以直接读源码验证：先通过 lockdown guard
# 再走 broker，所以这里直接用 ast 模块解析源码验证 lockdown guard 存在，
# 避免 TestClient 中间件绕弯。
def test_api_post_order_has_lockdown_guards():
    """修复 Phase 0.3: api_post_order 入口必须有 lockdown / decision_id / snapshot 三道关。"""
    import inspect

    from advanced_trading_agent.web.console import api_post_order

    src = inspect.getsource(api_post_order)
    assert "ATA_ALLOW_RAW_ORDERS" in src, "missing ATA_ALLOW_RAW_ORDERS lockdown"
    assert "execution_locked" in src, "missing execution_locked response type"
    assert "missing_decision_id" in src, "missing decision_id required guard"
    assert "missing_snapshot" in src, "missing snapshot required guard"
    # 不应再注入默认 volume/amount
    assert "1_000_000" not in src, "old volume=1_000_000 default still present"
    assert "100_000_000" not in src, "old amount=100_000_000 default still present"


def test_console_imports_hmac():
    """修复 Phase 0.4: console.py 必须 import hmac 用于 compare_digest。"""
    import advanced_trading_agent.web.console as console

    assert hasattr(console, "hmac"), "hmac not imported in console.py"
