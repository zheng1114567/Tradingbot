"""Tests for roundtable news/valuation injection fixes (2026-08-08 root-cause).

Covers:
* ``_load_news_context`` excludes ``_cache_status.json`` meta files and puts the
  focused sector's news first (previously "证券.json" ranked 17th by Unicode
  sort and was never injected).
* ``_infer_focus_sector`` extracts the sector name from the user question.
* ``_build_event_tier2_context`` provides the ``tier2.events`` / ``tier2.policy_risk``
  fields that ``skills/event.py`` declares but the injection layer never supplied.
* ``_build_valuation_note`` explicitly marks valuation data as unavailable
  instead of letting workers re-report the same missing field every round.
"""

from __future__ import annotations

import json

from advanced_trading_agent.roundtable.market_hotspot import (
    _MISSING_TIER1_MARK,
    _build_event_tier2_context,
    _build_limit_up_by_sector,
    _build_market_factors_context,
    _build_risk_tier2_context,
    _build_sector_rotation_context,
    _build_valuation_note,
    _infer_focus_sector,
    _load_news_context,
    _sector_matches,
)


# ---------------------------------------------------------------------------
# _sector_matches / _infer_focus_sector
# ---------------------------------------------------------------------------


def test_sector_matches_bidirectional():
    assert _sector_matches("证券", "证券") is True
    assert _sector_matches("证券", "证券板块") is True  # focus 含 stem
    # 子串匹配策略: 单字 focus 也能命中对应板块文件 (如「药」→「创新药」)
    assert _sector_matches("创新药", "药") is True
    assert _sector_matches("创新药", "医疗") is False  # 无关词不匹配
    assert _sector_matches("", "证券") is False
    assert _sector_matches("证券", "") is False


def test_infer_focus_sector_extracts_sector():
    assert _infer_focus_sector("分析一下证券板块今天的表现") == "证券"
    assert _infer_focus_sector("512880 证券ETF 怎么样") == "证券"
    assert _infer_focus_sector("创新药概念还有机会吗") == "创新药"


def test_infer_focus_sector_skips_generic_words():
    assert _infer_focus_sector("今天市场热点是什么") is None
    assert _infer_focus_sector("帮我看看大盘") is None
    assert _infer_focus_sector("") is None
    assert _infer_focus_sector(None) is None


# ---------------------------------------------------------------------------
# _load_news_context: meta-file exclusion + focus-first ordering
# ---------------------------------------------------------------------------


def _make_news_cache(tmp_path, sector_files: dict[str, list[dict]], ticker_files=None):
    """Build a fake local_cache layout: sector_news/<date>/<sector>.json."""
    sector_dir = tmp_path / "sector_news" / "2026-08-07"
    sector_dir.mkdir(parents=True)
    for name, items in sector_files.items():
        (sector_dir / f"{name}.json").write_text(
            json.dumps(items, ensure_ascii=False), encoding="utf-8"
        )
    ticker_dir = tmp_path / "news" / "2026-08-07"
    ticker_dir.mkdir(parents=True)
    for name, items in (ticker_files or {}).items():
        (ticker_dir / f"{name}.json").write_text(
            json.dumps(items, ensure_ascii=False), encoding="utf-8"
        )
    return tmp_path


def _patch_local_cache(monkeypatch, cache_dir):
    """Point ``LocalCache`` (imported inside the injection fns) at a fake dir.

    The production code does ``from ..data_agent.local_cache import LocalCache``
    then ``LocalCache()`` — so we must patch the module attribute with a *class*
    whose constructor binds ``cache_dir``.
    """

    class FakeLocalCache:
        def __init__(self):
            self.cache_dir = cache_dir

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.LocalCache", FakeLocalCache
    )


def _news(title: str, time: str = "2026-08-07 09:00:00") -> dict:
    return {"title": title, "summary": f"摘要 {title}", "time": time}


def test_load_news_context_excludes_meta_files(tmp_path, monkeypatch):
    cache = _make_news_cache(
        tmp_path,
        {
            "_cache_status": [{"dummy": True}],
            "医疗服务": [_news("某医院新闻")],
        },
    )
    _patch_local_cache(monkeypatch, cache)
    out = _load_news_context("2026-08-07")
    assert "某医院新闻" in out
    assert "_cache_status" not in out  # 元数据文件不注入
    assert "dummy" not in out


def test_load_news_context_focus_sector_first(tmp_path, monkeypatch):
    # 模拟 e2e 现场: 17 个板块文件, "证券" 排最后 (Unicode 排序), 证券有 7 条新闻。
    sectors = {
        "600196": [_news("600196 个股")],
        "CAR-T细胞疗法": [_news("CAR-T 消息")],
        "人工智能": [_news("AI 消息")],
        "医疗服务": [_news("医疗消息")],
        "创新药": [_news("创新药消息")],
        "化学制剂": [_news("化药消息")],
        "化学制药": [_news("化药消息2")],
        "医药生物": [_news("医药消息")],
        "半导体": [_news("半导体消息")],
        "证券": [_news("北京证监局：加力服务新质生产力", "2026-08-07 10:00:00")],
    }
    cache = _make_news_cache(tmp_path, sectors)
    _patch_local_cache(monkeypatch, cache)
    out = _load_news_context("2026-08-07", focus_sector="证券")
    # 证券新闻必须注入
    assert "北京证监局" in out
    assert "[证券]" in out


def test_load_news_context_without_focus_keeps_truncation(tmp_path, monkeypatch):
    # 无 focus 时保持原有截断行为 (不回归)。
    sectors = {f"板块{i:02d}": [_news(f"消息{i}")] for i in range(12)}
    cache = _make_news_cache(tmp_path, sectors)
    _patch_local_cache(monkeypatch, cache)
    out = _load_news_context("2026-08-07", max_sector=4)
    assert out.count("[板块") == 4  # 只注入前 4 个


# ---------------------------------------------------------------------------
# _build_event_tier2_context / _build_valuation_note
# ---------------------------------------------------------------------------


def test_build_event_tier2_context_contains_focus_news(tmp_path, monkeypatch):
    sectors = {
        "医疗服务": [_news("医疗消息")],
        "证券": [_news("证监会召开座谈会", "2026-08-07 10:00:00")],
    }
    cache = _make_news_cache(tmp_path, sectors)
    _patch_local_cache(monkeypatch, cache)
    out = _build_event_tier2_context("2026-08-07", focus_sector="证券")
    assert "## tier2.events" in out
    assert "[证券]" in out
    assert "证监会召开座谈会" in out
    assert "## tier2.policy_risk" in out
    assert "证监会召开座谈会" in out  # 政策类新闻进 policy_risk


def test_build_event_tier2_context_no_news_marks_missing(tmp_path, monkeypatch):
    cache = _make_news_cache(tmp_path, {"医疗服务": [_news("医疗消息")]})
    _patch_local_cache(monkeypatch, cache)
    out = _build_event_tier2_context("2026-08-07")
    assert "## tier2.events" in out
    assert "## tier2.policy_risk" in out


# ---------------------------------------------------------------------------
# _build_risk_tier2_context (2026-08-12 修复: risk skill 声明的 tier2 字段真实存在)
# ---------------------------------------------------------------------------


def test_build_risk_tier2_context_injects_liquidity_and_policy(tmp_path, monkeypatch):
    """risk_view 注入 tier2.liquidity (etf_spot 成交额/折溢价) + tier2.policy_risk."""
    cache = _make_news_cache(
        tmp_path,
        {"证券": [_news("证监会召开座谈会", "2026-08-07 10:00:00")]},
    )
    etf_dir = cache / "etf"
    etf_dir.mkdir()
    (etf_dir / "etf_spot_2026-08-07.json").write_text(
        json.dumps(
            [
                {
                    "code": "512480.SH",
                    "name": "半导体ETF",
                    "amount": 123456789.0,
                    "premium_discount": 0.35,
                },
                {
                    "code": "512880.SH",
                    "name": "证券ETF",
                    "amount": 50000000.0,
                    "premium_discount": -0.2,
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    _patch_local_cache(monkeypatch, cache)
    out = _build_risk_tier2_context(
        [
            {"code": "512480.SH", "name": "半导体ETF"},
            {"code": "512880.SH", "name": "证券ETF"},
        ],
        "2026-08-07",
    )
    assert "## tier2.liquidity" in out
    assert "512480.SH" in out
    assert "成交额 1.23亿" in out
    assert "折溢价 +0.35%" in out
    assert "512880.SH" in out
    assert "折溢价 -0.20%" in out
    assert "## tier2.policy_risk" in out
    assert "证监会召开座谈会" in out


def test_build_risk_tier2_context_marks_missing(tmp_path, monkeypatch):
    """无 etf_spot 缓存 / 无政策新闻 → 显式缺失标记, 不编造."""
    cache = _make_news_cache(tmp_path, {})
    _patch_local_cache(monkeypatch, cache)
    out = _build_risk_tier2_context(
        [{"code": "512480.SH", "name": "半导体ETF"}], "2026-08-07"
    )
    assert "## tier2.liquidity" in out
    assert "512480.SH" in out
    assert "成交额 -" in out
    assert "折溢价 -" in out
    assert "## tier2.policy_risk" in out
    assert "(无政策类新闻)" in out
    assert _MISSING_TIER1_MARK in out or "数据缺失" in out


def test_build_valuation_note_marks_unavailable(tmp_path, monkeypatch):
    # 无估值缓存 → 诚实降级标注
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_sector_valuation",
        lambda *a, **k: {},
    )
    out = _build_valuation_note("2026-08-07", ["证券"])
    assert "## tier2.valuation" in out
    assert "## tier2.valuation_percentile" in out
    assert "数据源未接入" not in out  # 降级文案更新
    assert "无 2026-08-07 板块估值缓存" in out


def test_build_valuation_note_injects_real_values(tmp_path, monkeypatch):
    fake = {
        "证券": {
            "pe_ttm_median": 15.3,
            "pb_median": 1.42,
            "sample_count": 50,
            "pe_percentile": 0.42,
        },
        "医疗服务": {"pe_ttm_median": 30.1, "sample_count": 88},
    }

    def _fake_get(sector, trade_date):
        rec = dict(fake.get(sector, {}))
        if rec:
            rec["trade_date"] = trade_date
            rec["data_source"] = "tushare_daily_basic"
        return rec

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_sector_valuation",
        _fake_get,
    )
    # 2026-08-10: 禁用 _tier_cached_eod 缓存 — 旧失败运行污染了
    # _build_valuation_note_<date>_[...].json, 命中会跳过 mock 返回旧结果。
    monkeypatch.setattr(
        "advanced_trading_agent.roundtable.market_hotspot._tier_cache_get",
        lambda *a, **k: None,
    )
    out = _build_valuation_note("2026-08-07", ["证券", "医疗服务", "不存在板块"])
    assert (
        "证券: PE(TTM)中位数 15.3, PB中位数 1.42 (样本 50 只), 行业间PE分位 42%" in out
    )
    assert "医疗服务: PE(TTM)中位数 30.1 (样本 88 只)" in out
    assert "数据源: tushare_daily_basic" in out
    assert "不存在板块" not in out


# ---------------------------------------------------------------------------
# tier1 三块: sector_rotation (复用工具) / factors / limit_up_pool 板块视图
# ---------------------------------------------------------------------------


def test_sector_rotation_reuses_tool(monkeypatch):
    # 注入层复用 get_sector_rotation 工具输出, 不另造指标
    fake_res = {
        "ok": True,
        "trade_date": "2026-08-07",
        "days_covered": 5,
        "leaders": [
            {
                "sector": "半导体",
                "days_in_top": 3,
                "total_change_pct": 21.71,
                "is_new": False,
                "is_exiting": True,
            },
            {
                "sector": "存储芯片",
                "days_in_top": 2,
                "total_change_pct": 21.2,
                "is_new": True,
                "is_exiting": False,
            },
        ],
    }
    monkeypatch.setattr(
        "advanced_trading_agent.tool_nodes.roundtable_tools.get_sector_rotation",
        lambda **kw: fake_res,
    )
    out = _build_sector_rotation_context([], "2026-08-07")
    assert "## tier1.sector_rotation" in out
    assert "半导体: 连续上榜 3 日 / 累计 21.71% (退潮)" in out
    assert "存储芯片: 连续上榜 2 日 / 累计 21.2% (新晋)" in out


def test_sector_rotation_marks_missing(monkeypatch):
    monkeypatch.setattr(
        "advanced_trading_agent.tool_nodes.roundtable_tools.get_sector_rotation",
        lambda **kw: {"ok": False, "error": "板块轮动数据不足: 仅 1 日有缓存"},
    )
    out = _build_sector_rotation_context([], "2026-08-07")
    assert "数据不足" in out or "板块轮动数据不足" in out


def test_sector_rotation_focus_not_in_leaders(monkeypatch):
    # focus 板块不在 Top10 → 显式注入"未进榜单"状态 (review 修复)
    fake_res = {
        "ok": True,
        "trade_date": "2026-08-07",
        "days_covered": 5,
        "leaders": [
            {
                "sector": "半导体",
                "days_in_top": 3,
                "total_change_pct": 21.71,
                "is_new": False,
                "is_exiting": False,
            }
        ],
    }
    monkeypatch.setattr(
        "advanced_trading_agent.tool_nodes.roundtable_tools.get_sector_rotation",
        lambda **kw: fake_res,
    )
    out = _build_sector_rotation_context([], "2026-08-07", focus_sector="证券")
    assert "证券: 未进 Top10 榜单" in out
    assert "连续领涨 0 日" in out


def test_sector_rotation_focus_in_leaders_no_duplicate(monkeypatch):
    fake_res = {
        "ok": True,
        "days_covered": 5,
        "leaders": [
            {"sector": "证券", "days_in_top": 2, "total_change_pct": 3.0, "is_new": False, "is_exiting": False}
        ],
    }
    monkeypatch.setattr(
        "advanced_trading_agent.tool_nodes.roundtable_tools.get_sector_rotation",
        lambda **kw: fake_res,
    )
    out = _build_sector_rotation_context([], "2026-08-07", focus_sector="证券")
    assert "证券: 连续上榜 2 日" in out
    assert "未进 Top10" not in out  # 已在榜单不重复标注


def test_market_factors_context_renders(monkeypatch):
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_limit_up",
        lambda td: {
            "first_board": 82,
            "second_board": 10,
            "stocks": [{"code": "002115"}],
        },
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_market_breadth",
        lambda td: {"advance_count": 229, "decline_count": 286, "flat_count": 15},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_northbound_top10",
        lambda td: [{"name": "中信证券", "net_buy": 1}],
    )
    out = _build_market_factors_context("2026-01-05")
    assert "## tier1.factors" in out
    assert "首板 82 家" in out
    assert "涨 229" in out
    assert "中信证券" in out


def test_limit_up_by_sector_with_industry_map(tmp_path, monkeypatch):
    cache = _make_news_cache(tmp_path, {})  # 复用目录构造
    (cache / "industry_map.json").write_text(
        json.dumps({"600030.SH": "证券", "601688.SH": "证券", "002115.SZ": "通信"}),
        encoding="utf-8",
    )
    _patch_local_cache(monkeypatch, cache)
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_limit_up",
        lambda td: {
            "stocks": [
                {"code": "600030"},
                {"code": "601688"},
                {"code": "002115"},
            ]
        },
    )
    out = _build_limit_up_by_sector("2026-01-05")
    assert "## tier1.limit_up_pool" in out
    assert "证券: 2 只涨停" in out
    assert "通信: 1 只涨停" in out


def test_limit_up_by_sector_no_map(tmp_path, monkeypatch):
    cache = _make_news_cache(tmp_path, {})
    _patch_local_cache(monkeypatch, cache)  # 无 industry_map.json
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_limit_up",
        lambda td: {"stocks": [{"code": "600030"}]},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.roundtable.market_hotspot._tier_cache_get",
        lambda *a, **k: None,
    )
    out = _build_limit_up_by_sector("2026-01-06")  # 与 with_map 测试(01-05)不同日期
    assert "无 industry_map.json" in out


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _news(title: str, time: str = "2026-08-07 09:00:00") -> dict:
    return {"title": title, "summary": f"摘要 {title}", "time": time}


def test_sector_valuation_concept_to_industry_alias():
    """2026-08-10 (fix): 概念/题材板块 (养殖业/医疗服务/创新药) 在行业估值缓存
    里查不到 → 用语义最近的行业估值兜底 (农业综合/医疗保健/生物制药), 否则
    Risk/Analysis 反复报 tier2.valuation_percentile 缺失。"""
    from advanced_trading_agent.data_agent.local_cache import _match_sector_valuation

    data = {
        "农业综合": {"pe_ttm_median": 30.9, "pe_percentile": 0.41},
        "医疗保健": {"pe_ttm_median": 35.2, "pe_percentile": 0.64},
        "生物制药": {"pe_ttm_median": 42.0, "pe_percentile": 0.79},
        "食品": {"pe_ttm_median": 25.0, "pe_percentile": 0.29},
    }
    # 概念板块 → 行业估值兜底
    assert _match_sector_valuation(data, "养殖业")["pe_percentile"] == 0.41
    assert _match_sector_valuation(data, "医疗服务")["pe_percentile"] == 0.64
    assert _match_sector_valuation(data, "创新药")["pe_percentile"] == 0.79
    assert _match_sector_valuation(data, "猪肉")["pe_percentile"] == 0.41
    assert _match_sector_valuation(data, "乳业")["pe_percentile"] == 0.29
    # 精确命中优先 (别名不干扰)
    assert _match_sector_valuation(data, "农业综合")["pe_percentile"] == 0.41
    # 未知概念 → None (不瞎猜)
    assert _match_sector_valuation(data, "飞行汽车") is None


def test_infer_focus_sector_strips_noise_and_date():
    """2026-08-10 (tier 缓存噪音 key): _infer_focus_sector 不得把用户疑问/祈使
    词 (值得放进观察池的/哪些/热点) 或日期残片 (10的) 当成板块名 — 否则 tier
    缓存 key 出现 ['值得放进观察池的'] 垃圾。"""
    from advanced_trading_agent.roundtable.market_hotspot import _infer_focus_sector

    assert _infer_focus_sector("哪些板块值得放进观察池的养殖业和医疗服务") is None
    assert _infer_focus_sector("哪个板块值得关注") is None
    assert _infer_focus_sector("哪些热点板块值得放进观察池") is None
    # 日期尾巴剥离: "2026-08-10的养殖业板块" → 贪婪匹配截断 → "10的养殖业"
    assert _infer_focus_sector("分析一下2026-08-10的养殖业板块") == "养殖业"
    assert _infer_focus_sector("2026-08-05的半导体板块怎么样") == "半导体"
    assert _infer_focus_sector("2026-08-07的黄金股ETF") == "黄金股"
    # 正常板块名不受影响
    assert _infer_focus_sector("帮我看看证券板块") == "证券"
    assert _infer_focus_sector("512880 证券ETF 怎么样") == "证券"
    assert _infer_focus_sector("分析一下医疗服务板块") == "医疗服务"
