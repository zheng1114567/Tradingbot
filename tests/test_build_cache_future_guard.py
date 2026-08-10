"""build_cache 未来日期防护测试 (2026-08-10 未来数据污染修复).

背景: 并发评估会话用 build_cache --date 2026-09-01 构建了 86 个未来工件
(系统日期 2026-08-10) — 未来日期数据源返回的是旧/空数据, 圆桌可能读到
"标着未来日期实为旧数据"的错位缓存。build() 现在对未来交易日抛
FutureDateError。
"""
from __future__ import annotations

import pytest

from advanced_trading_agent.data_agent.build_cache import build
from advanced_trading_agent.data_agent.trading_calendar import FutureDateError


def test_build_rejects_future_trade_date(tmp_path):
    """未来交易日 → FutureDateError, 禁止构建未来缓存。"""
    with pytest.raises(FutureDateError):
        build(trade_date="2099-01-01", output_dir=str(tmp_path))
