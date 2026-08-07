"""圆桌角色的白名单工具 (2026-08-08, ADR-XXXX).

设计约束:
- 全部走项目现有免费数据链 (eastmoney/akshare/sina/cls/mootdx + 本地缓存),
  **不需要任何 API key** (公共免费接口 + vendor_throttle 限流保护)。
- 只读/确定性: 缓存优先, 联网仅 search_news; 工具失败返回空结果 + 错误信息,
  不抛异常 (LLM 工具调用必须可容错, 防圆桌中断)。
- 按角色分配 (registry.AGENT_TOOL_NAMES): Event→search_news, Market→
  get_sector_rank+search_news, Analysis→get_daily_bars, Risk→get_etf_spot_detail。
- LLM 不得调未注册工具 (registry 白名单, AGENTS.md §3.5)。

返回约定: 所有工具返回 ``dict``, 含 ``ok: bool`` 与数据字段; 失败时
``ok=False`` + ``error`` 说明, LLM 应据"数据不足"处理而非编造。
"""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from typing import Any

logger = logging.getLogger(__name__)


def _today_iso() -> str:
    return date.today().isoformat()


_EM_SEARCH_URL = "https://search-api-web.eastmoney.com/search/jsonp"

# 通用 web 搜索 (免费无 key): cn.bing.com (中国网络可用, 实测 200 + 真实结果;
# DuckDuckGo 在中国被墙 HTTP 000)。带 UA/referer + vendor_throttle 限流。
_BING_SEARCH_URL = "https://cn.bing.com/search"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


def web_search(query: str = "", limit: int = 5) -> dict[str, Any]:
    """通用 web 搜索 (cn.bing.com, 免费无 API key, 不限 A 股数据域).

    参数:
        query: 搜索词 (如"创新药政策 2026" / "美联储 利率决议" / 任何主题)
        limit: 最多返回条数 (默认 5, 上限 10)

    返回: {"ok", "query", "count", "records": [{title, url, snippet}]}
    网络失败/被拦截 → ok=False + error (不抛异常, 不阻断圆桌)。
    """
    import requests

    from bs4 import BeautifulSoup

    from ..data_agent.vendor_throttle import call_with_vendor_guard

    q = str(query or "").strip()
    if not q:
        return {"ok": False, "query": q, "records": [], "error": "query 必填"}
    limit = max(1, min(int(limit or 5), 10))

    def _fetch() -> list[dict[str, Any]]:
        headers = {
            "User-Agent": _UA,
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": "https://cn.bing.com/",
        }
        params = {"q": q, "count": str(limit), "setlang": "zh-hans"}
        r = requests.get(
            _BING_SEARCH_URL, params=params, headers=headers, timeout=10
        )
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        out: list[dict[str, Any]] = []
        for li in soup.select("li.b_algo")[:limit]:
            h2 = li.find("h2")
            a = h2.find("a") if h2 else li.find("a")
            if not a:
                continue
            title = " ".join(a.get_text(" ", strip=True).split())[:120]
            url = str(a.get("href") or "").strip()
            if not url or url.startswith("javascript:"):
                continue
            p = li.find("p")
            snippet = " ".join((p or li).get_text(" ", strip=True).split())[:300]
            out.append({"title": title, "url": url, "snippet": snippet})
        return out

    try:
        records = call_with_vendor_guard("free_http", _fetch)
    except Exception as exc:  # noqa: BLE001 - 工具容错
        logger.debug("web_search(%s) failed: %s", q, exc)
        return {"ok": False, "query": q, "records": [], "error": f"搜索失败: {str(exc)[:120]}"}
    if not records:
        return {"ok": False, "query": q, "records": [], "error": "无结果 (可能被反爬或关键词无结果)"}
    return {"ok": True, "query": q, "count": len(records), "records": records}


def _search_em_news(keyword: str, limit: int) -> list[dict[str, Any]]:
    """东财 search-api-web 直拉 (免费无 key, 项目 akshare 补丁同源).

    返回 [{title, time, summary}] 原始新闻列表; 失败抛异常由调用方降级。
    """
    import requests
    from urllib.parse import quote

    from ..data_agent.vendor_throttle import call_with_vendor_guard

    def _fetch() -> list[dict[str, Any]]:
        params = {
            "cb": "x",
            "param": json.dumps(
                {
                    "uid": "",
                    "keyword": keyword,
                    "type": ["cmsArticleWebOld"],
                    "pageindex": 1,
                    "pagesize": limit,
                },
                ensure_ascii=False,
            ),
        }
        # referer 必须 latin-1 可编码 → keyword URL 编码 (中文直接进 header 会崩)
        headers = {"referer": f"https://so.eastmoney.com/news/s?keyword={quote(keyword)}"}
        r = requests.get(_EM_SEARCH_URL, params=params, headers=headers, timeout=8)
        r.raise_for_status()
        text = r.text.strip()
        if text.startswith("x(") and text.endswith(")"):
            text = text[2:-1]
        data = json.loads(text)
        return (data.get("result") or {}).get("cmsArticleWebOld") or []

    return call_with_vendor_guard("eastmoney", _fetch)


def search_news(
    keyword: str = "",
    trade_date: str = "",
    limit: int = 10,
) -> dict[str, Any]:
    """搜索 A 股新闻/公告 (免费源, 无需 API key).

    优先东财 search-api-web 直拉 (keywords 搜索不限个股代码); 失败/无结果
    降级 get_news vendor 链 (eastmoney/akshare/sina/cls)。全程 vendor_throttle
    限流保护, 不触发 bash/curl (运行时 LLM 无 shell 权限)。

    参数:
        keyword: 关键词 (个股代码/名称/板块/事件, 必填)
        trade_date: 交易日 (YYYY-MM-DD, 默认今天)
        limit: 最多返回条数 (默认 10, 上限 30)

    返回: {"ok", "records": [{title, time, source, summary}], "keyword", ...}
    网络失败/无结果 → ok=False + error (不抛异常)。
    """
    kw = str(keyword or "").strip()
    if not kw:
        return {"ok": False, "keyword": kw, "records": [], "error": "keyword 必填"}
    limit = max(1, min(int(limit or 10), 30))
    # 默认交易日 resolve 到最近交易日 (非交易日 get_news 链会返回空)
    from ..data_agent.trading_calendar import resolve_market_trade_date

    td = str(trade_date or "").strip() or resolve_market_trade_date(_today_iso())

    # 1) 东财 search-api-web 直拉 (keyword 搜索)
    try:
        em_rows = _search_em_news(kw, limit)
        records = []
        for r in em_rows[:limit]:
            if not isinstance(r, dict):
                continue
            records.append(
                {
                    "title": str(r.get("title") or "")[:120],
                    "time": str(r.get("date") or r.get("time") or ""),
                    "source": "eastmoney",
                    "summary": str(
                        r.get("content") or r.get("summary") or r.get("title") or ""
                    )[:300],
                }
            )
        if records:
            return {
                "ok": True,
                "keyword": kw,
                "trade_date": td,
                "count": len(records),
                "records": records,
            }
    except Exception as exc:  # noqa: BLE001 - 降级
        logger.debug("eastmoney search failed for %s: %s", kw, exc)

    # 2) 降级: get_news vendor 链
    from ..data_agent.vendor_router import route_to_vendor

    try:
        rows = route_to_vendor(
            "get_news",
            keyword=kw,
            trade_date=td,
            limit=limit,
        )
    except Exception as exc:  # noqa: BLE001 - 工具容错
        logger.debug("search_news(%s) vendor chain failed: %s", kw, exc)
        return {
            "ok": False,
            "keyword": kw,
            "records": [],
            "error": f"新闻搜索失败: {str(exc)[:120]}",
        }
    if not isinstance(rows, list) or not rows:
        return {
            "ok": False,
            "keyword": kw,
            "records": [],
            "error": "无结果 (数据不足)",
        }
    out = []
    for r in rows[:limit]:
        if not isinstance(r, dict):
            continue
        out.append(
            {
                "title": str(r.get("title") or r.get("content") or "")[:120],
                "time": str(r.get("time") or r.get("publish_time") or r.get("date") or ""),
                "source": str(r.get("source") or r.get("data_source") or ""),
                "summary": str(r.get("summary") or r.get("content") or "")[:300],
            }
        )
    return {"ok": True, "keyword": kw, "trade_date": td, "count": len(out), "records": out}


def get_sector_rank(trade_date: str = "", top_n: int = 10) -> dict[str, Any]:
    """读本地板块排名缓存 (评分/涨跌幅/强度), 毫秒级只读.

    数据源: local_cache/sector_ranking_<trade_date>.json (build_cache 生成,
    交易日归一). 无当日缓存 → 回退最近交易日文件 (point-in-time, 不泄漏未来).
    """
    from ..data_agent.local_cache import LocalCache
    from ..data_agent.trading_calendar import resolve_market_trade_date

    td = resolve_market_trade_date(trade_date or _today_iso())
    cache_dir = LocalCache().cache_dir
    path = cache_dir / f"sector_ranking_{td}.json"
    if not path.exists():
        return {
            "ok": False,
            "trade_date": td,
            "records": [],
            "error": f"无 {td} 板块排名缓存",
        }
    try:
        rows = json.loads(path.read_text("utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return {"ok": False, "trade_date": td, "records": [], "error": str(exc)}
    if not isinstance(rows, list):
        return {"ok": False, "trade_date": td, "records": [], "error": "格式异常"}
    top_n = max(1, min(int(top_n or 10), 50))
    out = []
    for r in rows[:top_n]:
        if not isinstance(r, dict):
            continue
        out.append(
            {
                "sector": str(r.get("sector_name") or r.get("name") or "-"),
                "change_pct": r.get("change_pct"),
                "strength": r.get("strength_score"),
                "rank": r.get("rank"),
            }
        )
    return {"ok": True, "trade_date": td, "count": len(out), "records": out}


def get_etf_spot_detail(
    code: str = "",
    trade_date: str = "",
) -> dict[str, Any]:
    """读 ETF 实时 spot 缓存 (成交额/溢价率/涨跌幅), Risk 否决依据. 只读.

    数据源: local_cache/etf/etf_spot_<date>.json (build 预拉, 1571 只).
    """
    from ..data_agent.local_cache import get_cached_etf_spot
    from ..data_agent.trading_calendar import resolve_market_trade_date

    td = resolve_market_trade_date(trade_date or _today_iso())
    code_key = str(code or "").strip()
    if not code_key:
        return {"ok": False, "code": "", "error": "code 必填"}
    try:
        spot = get_cached_etf_spot(td)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": code_key, "error": str(exc)}
    hit = None
    for r in spot:
        if not isinstance(r, dict):
            continue
        if str(r.get("code") or "") == code_key or str(r.get("raw_code") or "") == code_key:
            hit = r
            break
    if hit is None:
        return {
            "ok": False,
            "code": code_key,
            "error": f"{code_key} 不在 ETF spot 缓存 (数据不足)",
        }
    return {
        "ok": True,
        "code": code_key,
        "name": str(hit.get("name") or ""),
        "latest_price": hit.get("latest_price"),
        "change_pct": hit.get("change_pct"),
        "amount": hit.get("amount"),
        "premium_discount": hit.get("premium_discount"),
        "volume": hit.get("volume"),
    }


def get_daily_bars(
    code: str = "",
    days: int = 60,
    end_date: str = "",
) -> dict[str, Any]:
    """读日线 OHLCV 缓存 (SQLite 主读 + parquet 惰性迁移), 只读不联网.

    参数:
        code: 股票/ETF 代码 (如 600276.SH / 589720.SH)
        days: 回溯天数 (默认 60, 上限 250)
        end_date: 截止交易日 (默认今天)

    返回: {"ok", "code", "records": [{trade_date, open, high, low, close, volume}]}
    """
    from ..data_agent.local_cache import get_cached_daily
    from ..data_agent.trading_calendar import resolve_market_trade_date

    code_key = str(code or "").strip()
    if not code_key:
        return {"ok": False, "code": "", "records": [], "error": "code 必填"}
    days = max(5, min(int(days or 60), 250))
    end = resolve_market_trade_date(end_date or _today_iso())
    start = (date.fromisoformat(end) - timedelta(days=days)).isoformat()
    try:
        rows = get_cached_daily(
            code_key,
            start_date=start,
            end_date=end,
            allow_online_repair=False,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": code_key, "records": [], "error": str(exc)}
    if not isinstance(rows, list) or not rows:
        return {
            "ok": False,
            "code": code_key,
            "records": [],
            "error": "无日线缓存 (数据不足)",
        }
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        out.append(
            {
                "trade_date": str(r.get("trade_date") or r.get("date") or ""),
                "open": r.get("open"),
                "high": r.get("high"),
                "low": r.get("low"),
                "close": r.get("close"),
                "volume": r.get("volume"),
                "pct_chg": r.get("pct_chg"),
            }
        )
    return {"ok": True, "code": code_key, "days": days, "count": len(out), "records": out}
