"""P1-2 契约测试: DataPrep「就绪」必须覆盖 worker 注入层的真实缓存依赖.

背景 (2026-08-12 审计): ``cache_readiness.build_local_cache_readiness`` 曾是圆桌
「就绪」判定的单一事实源 (DataPrep 的 coverage_score / gaps 全部来自它), 但
roundtable 注入层 (``market_hotspot.py`` 的 ``_build_*_context`` helper) 给
worker 拼的 ``tier1.*`` / ``tier2.*`` 数据视图还依赖 ``etf/etf_spot_<date>.json``、
``etf/daily/``、``market_breadth_<date>.json``、``industry_map.json``、
``sector_valuation_<date>.json`` 等文件 —— 这些此前不在 readiness 检查里,
DataPrep 判 ready 时注入层可能全缺 → Risk 流动性 / Analysis 动量 / 估值注入
标"数据缺失" (Risk 系统性 neutral 的根因之一)。

本测试把注入层依赖显式声明为契约, 断言: 每个注入域依赖的缓存文件/目录
都已被 readiness 检查项覆盖 (无论 required 与否)。新增注入依赖时若忘了在
readiness 登记, 测试会红。
"""

from __future__ import annotations

from advanced_trading_agent.data_agent.cache_readiness import (
    build_local_cache_readiness,
)

# 注入层依赖清单 (来源: roundtable/market_hotspot.py 各 _build_*_context helper,
# 2026-08-12 审计)。文件模式里的 {td} 会被替换为 trade_date。
INJECTION_DEPS: dict[str, list[str]] = {
    # Market worker
    "tier1.sentiment": [  # _build_market_tier1_context
        "limit_up_{td}.json",
        "market_breadth_{td}.json",
    ],
    "tier1.capital": [  # _build_market_tier1_context
        "northbound_top10_{td}.json",
    ],
    "tier1.sector_rotation": [  # _build_sector_rotation_context
        "sector_ranking_{td}.json",
    ],
    "tier1.limit_up_pool": [  # _build_limit_up_by_sector
        "limit_up_{td}.json",
        "industry_map.json",
    ],
    "tier1.factors": [  # _build_market_factors_context
        "limit_up_{td}.json",
        "market_breadth_{td}.json",
        "northbound_top10_{td}.json",
    ],
    # Event worker
    "tier2.events": [  # _build_event_tier2_context
        "sector_news/{td}/",
        "news/{td}/",
    ],
    "tier2.policy_risk": [  # _build_event_tier2_context + _build_risk_tier2_context
        "sector_news/{td}/",
    ],
    # Analysis worker
    "tier2 动量": [  # _build_analysis_tier2_context
        "etf/daily/",
    ],
    "tier2.valuation": [  # _build_valuation_note
        "sector_valuation_{td}.json",
    ],
    # Risk worker
    "tier2.liquidity": [  # _build_risk_tier2_context
        "etf/etf_spot_{td}.json",
    ],
    # 公共: ETF 候选池 (所有 worker 的 etf_block)
    "etf_block": [  # _build_etf_pool_context
        "etf/etf_spot_{td}.json",
    ],
}


def _norm(path: str) -> str:
    return path.replace("\\", "/")


def _covered(resolved: str, items: list[dict]) -> bool:
    """True 当某检查项的 path 覆盖 ``resolved`` (文件 endswith / 目录 prefix)."""
    target = _norm(f"local_cache/{resolved}")
    for item in items:
        p = _norm(str(item.get("path") or ""))
        if resolved.endswith("/"):
            # 目录依赖: 检查项 path (绝对路径) 以该目录结尾
            if p.endswith(target.rstrip("/")):
                return True
        elif p.endswith(_norm(resolved)):
            return True
    return False


def test_injection_deps_are_covered_by_readiness_checks(tmp_path):
    """每个注入域依赖的缓存文件/目录都已被 readiness 检查项登记."""
    td = "2026-07-10"
    result = build_local_cache_readiness(td, output_dir=tmp_path, require_news=True)
    items = result["items"]
    missing = [
        f"{domain}: {dep.format(td=td)}"
        for domain, deps in INJECTION_DEPS.items()
        for dep in deps
        if not _covered(dep.format(td=td), items)
    ]
    assert not missing, (
        "注入域依赖未纳入 readiness 检查 (DataPrep 判 ready ≠ worker 能读到): "
        + "; ".join(missing)
    )


def test_required_checks_cover_core_injection_domains(tmp_path):
    """DataPrep 默认调用 (require_news=False) 时, 核心注入域仍是 required."""
    result = build_local_cache_readiness("2026-07-10", output_dir=tmp_path)
    required = {item["id"] for item in result["items"] if item["required"]}
    assert {
        "limit_up",
        "dragon_tiger",
        "northbound",
        "sector_ranking",
        "risk_snapshot",
    } <= required
    assert "daily_manifest" in required
    # 2026-08-12 (P1-2): etf_spot 是 Risk 流动性硬输入, 必须 required
    assert "etf_spot" in required


def test_new_injection_dep_must_be_registered_in_readiness():
    """新增注入依赖时, 先更新 INJECTION_DEPS 再在 readiness 登记.

    防止有人往 INJECTION_DEPS 加条目后忘记在 cache_readiness.py 加检查项
    (上一个测试已覆盖); 本测试兜底保证映射表本身至少有一条能验证守卫生效。
    """
    assert len(INJECTION_DEPS) >= 10, "注入依赖映射表不应被删空"
    assert "etf/daily/" in INJECTION_DEPS["tier2 动量"]
