"""collector.py 接口接入测试 (2026-08-13).

覆盖本轮修复:
1. ``get_capital_flow_eastmoney`` — config ``capital_flow`` 链声明但实现
   从未落地的在线源 (东财 push2 fflow, 免费无 key)。
2. ``get_etf_premium_discount_local`` — ETF 折溢价从本地 spot 缓存读
   (离线可复现, 不再依赖 akshare 在线拉全市场)。
3. ``register_all_vendors`` 注册表与 config ``data_vendors`` 声称对齐
   (无 missing_impl 噪音)。
"""

from __future__ import annotations

import pytest

from advanced_trading_agent.data_agent import collector
from advanced_trading_agent.data_agent.vendor_router import (
    get_vendor_chain,
    get_vendor_impl,
)


# ── get_capital_flow_eastmoney ───────────────────────────────────────────


def _fake_fflow_response(klines: list[str]) -> dict:
    return {"data": {"klines": klines}}


def test_capital_flow_eastmoney_parses_klines(monkeypatch):
    """fflow klines → 对齐 _summarize_capital 的字段 (net_inflow_main 等)."""
    calls: list[tuple] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append((url, params))
        return _FakeResponse(
            _fake_fflow_response(
                [
                    "2026-08-06,-1000000.0,-200000.0,300000.0,-900000.0,-100000.0",
                    "2026-08-07,-116062624.0,-252559.0,116315168.0,-108712640.0,-7349984.0",
                ]
            )
        )

    monkeypatch.setattr(collector.requests, "get", fake_get)
    records = collector.get_capital_flow_eastmoney(
        code="600519.SH", start_date="2026-07-01", end_date="2026-08-07"
    )
    assert len(records) == 2
    last = records[-1]
    # 主力净流入 = f52 = -116062624
    assert last["net_inflow_main"] == -116062624.0
    # 兼容别名 (DataAgent._summarize_capital 的 candidates)
    assert last["net_mf_amount"] == -116062624.0
    # 散户 = 小单 + 中单 = -252559 + 116315168
    assert last["net_inflow_retail"] == pytest.approx(-252559.0 + 116315168.0)
    assert last["trade_date"] == "2026-08-07"
    assert last["code"] == "600519.SH"
    assert last["data_source"] == "eastmoney_push2"
    # 请求带 secid 映射 (沪市 → 1.600519)
    assert calls and calls[0][1]["secid"] == "1.600519"


def test_capital_flow_eastmoney_sz_secid(monkeypatch):
    """深市代码 → secid 0.xxxxx."""
    seen: list[dict] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.append(params or {})
        return _FakeResponse(
            _fake_fflow_response(["2026-08-07,1.0,0.0,0.0,1.0,0.0"])
        )

    monkeypatch.setattr(collector.requests, "get", fake_get)
    collector.get_capital_flow_eastmoney(code="000001.SZ")
    assert seen and seen[0]["secid"] == "0.000001"


def test_capital_flow_eastmoney_empty_klines_raises(monkeypatch):
    """空 klines → VendorNotConfiguredError (调用方降级 local_cache)."""
    monkeypatch.setattr(
        collector.requests,
        "get",
        lambda *a, **k: _FakeResponse({"data": {"klines": []}}),
    )
    with pytest.raises(collector.VendorNotConfiguredError):
        collector.get_capital_flow_eastmoney(code="600519.SH")


def test_capital_flow_eastmoney_missing_code_raises():
    """无 code → NoMarketDataError (不发起网络)."""
    with pytest.raises(collector.NoMarketDataError):
        collector.get_capital_flow_eastmoney(code="")


# ── get_etf_premium_discount_local ────────────────────────────────────────


def test_etf_premium_discount_local_reads_cache(monkeypatch):
    """从 etf_spot 缓存读折溢价 (离线可复现)."""
    import advanced_trading_agent.data_agent.local_cache as lc

    monkeypatch.setattr(
        lc,
        "get_cached_etf_spot",
        lambda trade_date=None: [
            {
                "code": "512480.SH",
                "raw_code": "512480",
                "name": "半导体ETF",
                "premium_discount": 0.1,
                "latest_price": 1.23,
                "data_source": "akshare",
            }
        ],
    )
    result = collector.get_etf_premium_discount_local(code="512480.SH")
    assert result["code"] == "512480.SH"
    assert result["premium_discount"] == 0.1
    assert result["data_source"] == "akshare"


def test_etf_premium_discount_local_miss_raises(monkeypatch):
    """缓存无该 ETF → NoMarketDataError (vendor 链降级 akshare 在线)."""
    import advanced_trading_agent.data_agent.local_cache as lc

    monkeypatch.setattr(lc, "get_cached_etf_spot", lambda trade_date=None: [])
    with pytest.raises(collector.NoMarketDataError):
        collector.get_etf_premium_discount_local(code="512480.SH")


def test_get_daily_mootdx_includes_end_date(monkeypatch):
    """2026-08-14 (web 卡死修复 follow-up): mootdx 日线时间戳是 15:00 收盘,
    end 取次日 00:00 闭合区间才包含当天 — 否则 ``trade_date <= end`` (end=当天
    00:00) 把 end_date 当天行全部过滤, vendor 链退化到 baostock/eastmoney."""
    import pandas as pd

    fake_df = pd.DataFrame(
        {
            "datetime": [
                "2026-08-06 15:00",
                "2026-08-07 15:00",
                "2026-08-10 15:00",
            ],
            "open": [1.0, 1.0, 1.0],
            "high": [1.1, 1.1, 1.1],
            "low": [0.9, 0.9, 0.9],
            "close": [1.05, 1.06, 1.07],
            "vol": [100, 100, 100],
        }
    )
    fake_client = type("C", (), {"bars": lambda self, **kw: fake_df})()
    monkeypatch.setattr(collector, "_get_mootdx", lambda: fake_client)

    rows = collector.get_daily_mootdx(
        "510300.SH", start_date="2026-08-01", end_date="2026-08-10"
    )
    trade_dates = [r["trade_date"] for r in rows]
    # 修复前: end=当天 00:00 → 2026-08-10 15:00 被过滤 → 断言失败
    assert "2026-08-10" in trade_dates, f"end_date 当天缺失: {trade_dates}"
    assert len(rows) == 3


def test_moneyflow_local_no_name_error(monkeypatch):
    """回归: get_moneyflow_local 不再因 _today_iso 未定义而 NameError.

    2026-08-13 修复: 此前 ``_today_iso`` 在 collector.py 从未定义,
    local_cache 链的 moneyflow 缓存读取每次调用必抛 NameError,
    只能靠 eastmoney 在线兜底 (离线场景 moneyflow 直接缺失)。
    """
    import advanced_trading_agent.data_agent.local_cache as lc
    from pathlib import Path

    class _FakeCache:
        cache_dir = Path("/nonexistent")

    monkeypatch.setattr(lc, "LocalCache", _FakeCache)
    # 缓存文件不存在 → 返回 [] 而非抛异常 (vendor 链视为 no_data 降级)
    rows = collector.get_moneyflow_local(trade_date="2026-08-07")
    assert rows == []


# ── 注册表 ↔ config 声称对齐 (接口落空排查的回归保护) ─────────────────────


def test_capital_flow_eastmoney_registered():
    """get_capital_flow 链包含 eastmoney 且实现可路由."""
    collector.register_all_vendors()
    assert "eastmoney" in get_vendor_chain("get_capital_flow")
    assert get_vendor_impl("get_capital_flow", "eastmoney") is not None


def test_etf_premium_discount_local_registered():
    """get_etf_premium_discount 链包含 local_cache (优先于 akshare)."""
    collector.register_all_vendors()
    chain = get_vendor_chain("get_etf_premium_discount")
    assert "local_cache" in chain
    assert get_vendor_impl("get_etf_premium_discount", "local_cache") is not None


def test_no_missing_impl_in_declared_chains():
    """config data_vendors 声称的链不得全部落空 (幽灵接口).

    注意: market_data / a_share_specific 等 category 是多 method 共享链
    (get_daily 全链 + get_market_breadth 仅 local_cache/eastmoney), 允许
    个别声称无实现 (missing_impl 跳过), 但**每个 method 至少一个声称或
    追加注册的 vendor 可路由**, 且核心单点 (capital_flow/etf_data 等)
    不再出现"声称的在线源全未落地"的情况。
    """
    from advanced_trading_agent.config import config
    from advanced_trading_agent.data_agent.vendor_router import (
        TOOL_CATEGORIES,
        _VENDOR_IMPLEMENTATIONS,
    )

    collector.register_all_vendors()
    for cat, info in TOOL_CATEGORIES.items():
        cfg = config.get("data_vendors", {}).get(cat, "")
        chain = [v.strip() for v in str(cfg).split(",") if v.strip()]
        for method in info["tools"]:
            registered = _VENDOR_IMPLEMENTATIONS.get(method, {})
            assert registered, f"{method} 无任何已注册实现"
            # 声称链至少有一个可路由实现 (否则该 method 永远打 missing_impl)
            assert any(v in registered for v in chain), (
                f"{method} 声称链 {chain} 全部未注册 " f"(config data_vendors.{cat})"
            )


class _FakeResponse:
    """requests.Response 最小替身 (status_code + json())."""

    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self.payload
