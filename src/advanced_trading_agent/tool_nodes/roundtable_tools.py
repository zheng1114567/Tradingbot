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
    """通用 web 搜索, 后端可插拔: Brave Search API (需 BRAVE_API_KEY, ~0.5s)
    优先, 无 key 时回退 cn.bing.com 免费爬取 (~3s)。

    参数:
        query: 搜索词 (如"创新药政策 2026" / "美联储 利率决议" / 任何主题)
        limit: 最多返回条数 (默认 5, 上限 10)

    返回: {"ok", "query", "count", "records": [{title, url, snippet}]}
    网络失败/被拦截 → ok=False + error (不抛异常, 不阻断圆桌)。
    """
    import os

    import requests

    q = str(query or "").strip()
    if not q:
        return {"ok": False, "query": q, "records": [], "error": "query 必填"}
    limit = max(1, min(int(limit or 5), 10))

    # 1) Brave Search API (2026-08-13 接入): 有 key 时最快 (~0.5s, 稳定不反爬)
    brave_key = os.environ.get("BRAVE_API_KEY", "")
    if brave_key:
        try:
            r = requests.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": q, "count": str(limit), "search_lang": "zh-hans"},
                headers={"Accept": "application/json", "X-Subscription-Token": brave_key},
                timeout=6,
            )
            r.raise_for_status()
            data = r.json()
            results = (data.get("web") or {}).get("results") or []
            records = [
                {
                    "title": str(x.get("title") or "")[:120],
                    "url": str(x.get("url") or ""),
                    "snippet": " ".join(
                        str(x.get("description") or "").split()
                    )[:300],
                }
                for x in results[:limit]
                if x.get("url") and not str(x.get("url") or "").startswith("javascript:")
            ]
            if records:
                return {
                    "ok": True,
                    "query": q,
                    "count": len(records),
                    "records": records,
                    "source": "brave",
                }
        except Exception as exc:  # noqa: BLE001 - 回退 bing
            logger.debug("brave search failed for %s: %s", q, exc)

    # 2) 回退: cn.bing.com 免费爬取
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
        # 2026-08-13: 先查 Bing News 接口 — 通用 bing web 搜索对中文财经新闻
        # 几乎无效 (返回百科/门户首页), 但 bing.com/news/search 能精确命中
        # 当日财经快讯 (实测 "北京证监局 新质生产力" 首条即命中)。
        try:
            nr = requests.get(
                "https://www.bing.com/news/search",
                params={"q": q, "setlang": "zh-hans", "count": str(limit)},
                headers=headers,
                timeout=8,
            )
            nr.raise_for_status()
            nsoup = BeautifulSoup(nr.text, "html.parser")
            news_out: list[dict[str, Any]] = []
            for a in nsoup.select("a"):
                t = " ".join(a.get_text(" ", strip=True).split())
                href = str(a.get("href") or "")
                if len(t) < 12 or not href or href.startswith("javascript:"):
                    continue
                if t in [x["title"] for x in news_out]:
                    continue
                news_out.append({"title": t[:120], "url": href, "snippet": t[:300]})
                if len(news_out) >= limit:
                    break
            if news_out:
                return news_out
        except Exception:  # noqa: BLE001 - 回退通用搜索
            pass
        # 回退: 通用 bing web 搜索
        params = {"q": q, "count": str(limit), "setlang": "zh-hans"}
        r = requests.get(_BING_SEARCH_URL, params=params, headers=headers, timeout=10)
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
        return {
            "ok": False,
            "query": q,
            "records": [],
            "error": f"搜索失败: {str(exc)[:120]}",
        }
    if not records:
        return {
            "ok": False,
            "query": q,
            "records": [],
            "error": "无结果 (可能被反爬或关键词无结果)",
        }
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
        headers = {
            "referer": f"https://so.eastmoney.com/news/s?keyword={quote(keyword)}"
        }
        r = requests.get(_EM_SEARCH_URL, params=params, headers=headers, timeout=8)
        r.raise_for_status()
        text = r.text.strip()
        if text.startswith("x(") and text.endswith(")"):
            text = text[2:-1]
        data = json.loads(text)
        return (data.get("result") or {}).get("cmsArticleWebOld") or []

    return call_with_vendor_guard("eastmoney", _fetch)


def _search_news_local_cache(
    keyword: str, trade_date: str, limit: int
) -> dict[str, Any] | None:
    """优先读本地 news/sector_news 缓存; 命中返回 records, 否则 None.

    2026-08-13 (提速): worker 工具调用频繁触发网络 vendor 链 (东财/cls/sina),
    其中一些 vendor 连续失败会进 60-300s 熔断冷却, 导致"明明有缓存却卡死"。
    这里先查 build_cache 已落盘的板块/个股新闻缓存, 命中即毫秒返回。
    """
    import json as _json
    from pathlib import Path

    from ..config import config

    cache_dir = Path(config.get("results_dir")) / "local_cache"
    kw = keyword.strip()
    records: list[dict[str, Any]] = []

    def _append_file(path: Path, source: str) -> None:
        try:
            if not path.exists():
                return
            data = _json.loads(path.read_text(encoding="utf-8"))
            rows = data if isinstance(data, list) else [data]
            for r in rows:
                if not isinstance(r, dict):
                    continue
                records.append(
                    {
                        "title": str(r.get("title") or r.get("content") or "")[:120],
                        "time": str(
                            r.get("time")
                            or r.get("publish_time")
                            or r.get("date")
                            or ""
                        ),
                        "source": source,
                        "summary": str(
                            r.get("summary") or r.get("content") or ""
                        )[:300],
                    }
                )
        except Exception:  # noqa: BLE001 - 单文件损坏不影响
            pass

    # 1) 板块新闻缓存 sector_news/<td>/<kw>.json
    _append_file(cache_dir / "sector_news" / trade_date / f"{kw}.json", "local_cache")
    # 2) 个股新闻缓存 news/<td>/<code>.json (kw 可能是 6 位代码)
    if kw.isdigit() and len(kw) == 6:
        _append_file(cache_dir / "news" / trade_date / f"{kw}.json", "local_cache")
        _append_file(cache_dir / "news" / trade_date / f"{kw}_SZ.json", "local_cache")
        _append_file(cache_dir / "news" / trade_date / f"{kw}_SH.json", "local_cache")
    # 3) 宽容匹配: sector_news/<td>/ 下文件名含 kw (如 "证券" 命中 "证券")
    if not records:
        _dir = cache_dir / "sector_news" / trade_date
        try:
            if _dir.exists():
                for p in _dir.glob(f"*{kw}*.json"):
                    _append_file(p, "local_cache")
        except Exception:  # noqa: BLE001
            pass

    if not records:
        return None
    # 去重 (同标题只留一条) + 截断
    seen: set[str] = set()
    uniq: list[dict[str, Any]] = []
    for r in records:
        k = str(r.get("title") or "")
        if k and k in seen:
            continue
        if k:
            seen.add(k)
        uniq.append(r)
    return {
        "ok": True,
        "keyword": kw,
        "trade_date": trade_date,
        "count": len(uniq[:limit]),
        "records": uniq[:limit],
        "source": "local_cache",
    }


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

    # 0) 本地缓存优先 (2026-08-13 提速): 板块新闻缓存 sector_news/<td>/<kw>.json
    #    + 个股新闻缓存 news/<td>/<code>.json — 命中直接返回, 不触发网络 vendor
    #    链 (此前 vendor 连续失败熔断冷却 60-300s, worker 每次工具调用都卡死)。
    cached = _search_news_local_cache(kw, td, limit)
    if cached is not None:
        return cached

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

    # 2) 降级: bing news (2026-08-13) — 本地/东财都没有时, bing.com/news/search
    #    对中文财经新闻精确命中 (实测"北京证监局 新质生产力"首条即命中,
    #    "证券 板块"返回 5 条当日券商新闻), 免费无 key, ~1.5s。
    try:
        ws = web_search(query=kw, limit=limit)
        if ws.get("ok") and ws.get("records"):
            out = []
            for r in (ws.get("records") or [])[:limit]:
                if not isinstance(r, dict):
                    continue
                out.append(
                    {
                        "title": str(r.get("title") or "")[:120],
                        "time": str(r.get("time") or ""),
                        "source": "bing",
                        "summary": str(r.get("snippet") or r.get("title") or "")[:300],
                    }
                )
            if out:
                return {
                    "ok": True,
                    "keyword": kw,
                    "trade_date": td,
                    "count": len(out),
                    "records": out,
                    "source": "bing",
                }
    except Exception as exc:  # noqa: BLE001
        logger.debug("search_news(%s) bing fallback failed: %s", kw, exc)

    # 3) 最终降级: get_news vendor 链 (东财→akshare→sina→cls) — 2026-08-13 提速:
    #    链内每个 vendor 失败快速跳过 (不重试), 避免 17.7s 卡死。
    from ..data_agent.vendor_router import route_to_vendor

    try:
        rows = route_to_vendor(
            "get_news",
            keyword=kw,
            trade_date=td,
            limit=limit,
            _retry_max=0,  # 2026-08-13: 新闻源失败重试无意义, 快速失败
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
                "time": str(
                    r.get("time") or r.get("publish_time") or r.get("date") or ""
                ),
                "source": str(r.get("source") or r.get("data_source") or ""),
                "summary": str(r.get("summary") or r.get("content") or "")[:300],
            }
        )
    return {
        "ok": True,
        "keyword": kw,
        "trade_date": td,
        "count": len(out),
        "records": out,
    }


def get_sector_rank(trade_date: str = "", top_n: int = 10) -> dict[str, Any]:
    """读本地板块排名缓存 (评分/涨跌幅/强度), 毫秒级只读.

    数据源: local_cache/sector_ranking_<trade_date>.json (build_cache 生成,
    交易日归一). 无当日缓存 → 向前找最近有缓存文件的交易日 (2026-08-10 用户
    反馈: 周末/节假日/未构建日没有数据, 就用前几天的; point-in-time 不泄漏
    未来), 返回时带 ``fallback_from`` 标注实际数据日期。
    """
    from ..data_agent.local_cache import LocalCache
    from ..data_agent.trading_calendar import resolve_market_trade_date
    from datetime import date as _date, timedelta as _td

    td = resolve_market_trade_date(trade_date or _today_iso())
    cache_dir = LocalCache().cache_dir
    path = cache_dir / f"sector_ranking_{td}.json"
    fallback_from = ""
    if not path.exists():
        # 向前找最近有缓存文件的日期 (最多 10 个自然日)
        d = _date.fromisoformat(td)
        found = None
        for _ in range(10):
            d -= _td(days=1)
            cand = cache_dir / f"sector_ranking_{d.isoformat()}.json"
            if cand.exists():
                found = (d.isoformat(), cand)
                break
        if found is None:
            return {
                "ok": False,
                "trade_date": td,
                "records": [],
                "error": f"无 {td} 板块排名缓存",
            }
        fallback_from, path = found[0], found[1]
        td = fallback_from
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
    return {
        "ok": True,
        "trade_date": td,
        "count": len(out),
        "records": out,
        # 2026-08-10 (用户反馈): 实际数据日期 (fallback 时 ≠ 请求日)
        "fallback_from": fallback_from or td,
    }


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
        if (
            str(r.get("code") or "") == code_key
            or str(r.get("raw_code") or "") == code_key
        ):
            hit = r
            break
    if hit is None:
        return {
            "ok": False,
            "code": code_key,
            "error": f"{code_key} 不在 ETF spot 缓存 (数据不足)",
        }
    # 2026-08-10 (口径统一): 与注入 `_build_etf_pool_context` 一致 — 顶层
    # premium_discount 为 None 时回退 raw.基金折价率 (历史缓存常见: 顶层
    # 字段缺失但 raw 有值)。此前工具无 fallback → 同一缓存注入显示折溢、
    # 工具返回 null → LLM 判定"数据源不一致"。
    premium = hit.get("premium_discount")
    if premium is None and isinstance(hit.get("raw"), dict):
        raw_premium = hit["raw"].get("基金折价率")
        if raw_premium is not None:
            premium = raw_premium
    return {
        "ok": True,
        "code": code_key,
        "name": str(hit.get("name") or ""),
        "latest_price": hit.get("latest_price"),
        "change_pct": hit.get("change_pct"),
        "amount": hit.get("amount"),
        "premium_discount": premium,
        # 2026-08-10 (e2e 8.10): 委比 (raw.委比, 买卖盘压力) — Analysis/Risk 曾报
        "order_ratio": (
            (hit.get("raw") or {}).get("委比")
            if isinstance(hit.get("raw"), dict)
            else None
        ),
        "volume": hit.get("volume"),
        # 数据日期标注: 让 LLM 知道读的是哪个交易日的快照 (口径可追溯)
        "date": td,
    }


def get_index_daily(code: str = "000300", days: int = 5, trade_date: str = "") -> dict[str, Any]:
    """指数日线 (沪深300 等, mootdx 通达信 TCP, 不封 IP) — 超额对比基准.

    2026-08-10 (e2e 观测): Analysis/Event 反复报"沪深300 基准对比缺失" —
    tier1 未注入指数基准, 无法算相对强度/超额。指数走通达信 index 接口。
    ``trade_date`` 给定 (分析日) 时只返回 ≤ 该日的指数 (防未来数据泄漏)。

    返回: {"ok", "code", "records": [{trade_date, close, pctChg}], "summary"}
    """
    from ..data_agent.collector import _get_mootdx

    try:
        client = _get_mootdx()  # 2026-08-10: thread-local 池化, 不新建连接
        df = client.index_bars(
            symbol=str(code), frequency=9, offset=max(10, min(int(days or 5), 60) + 10)
        )
    except Exception as exc:  # noqa: BLE001 - 指数拉取失败返回空
        return {"ok": False, "code": code, "records": [], "error": str(exc)[:80]}
    if df is None or df.empty:
        return {"ok": False, "code": code, "records": [], "error": "无指数数据"}
    import pandas as pd

    df = df.copy()
    df["trade_date"] = pd.to_datetime(
        df["datetime"] if "datetime" in df.columns else df["date"], errors="coerce"
    )
    # 2026-08-10: 分析日过滤 — 历史日分析不得注入未来指数 (口径混用/未来泄漏)
    if trade_date:
        try:
            _cutoff = pd.Timestamp(trade_date)
            df = df[df["trade_date"] <= _cutoff]
        except (TypeError, ValueError):
            pass
    if df.empty:
        return {"ok": False, "code": code, "records": [], "error": "无 ≤trade_date 指数数据"}
    close = pd.to_numeric(df["close"], errors="coerce")
    df["pctChg"] = round(close.pct_change() * 100, 2)
    records = [
        {
            "trade_date": str(r["trade_date"])[:10],
            "close": float(r["close"]),
            "pctChg": None if pd.isna(r["pctChg"]) else float(r["pctChg"]),
        }
        for _, r in df.tail(6).iterrows()
    ]
    latest = records[-1] if records else {}
    return {
        "ok": True,
        "code": str(code),
        "records": records,
        "summary": f"{code} {latest.get('trade_date')} 收盘 {latest.get('close')} "
        f"涨跌 {latest.get('pctChg')}%",
    }


def get_etf_holdings(code: str = "", top_n: int = 10) -> dict[str, Any]:
    """ETF 前十大持仓 (天天基金 fundf10 — 免费, 东财 push2 被 DPI 屏蔽但 fundf10 域可用).

    2026-08-10 (e2e 8.10): Event/Analysis 反复报"ETF 成分股权重缺失" — 此前
    东财唯一源被屏蔽。实测 fundf10.eastmoney.com/FundArchivesDatas 可用。
    返回: {"ok", "code", "report_date", "holdings": [{code, name, weight_pct}]}
    """
    import re as _re

    code_key = str(code or "").strip()
    if not code_key:
        return {"ok": False, "code": "", "holdings": [], "error": "code 必填"}
    m6 = _re.search(r"(\d{6})", code_key)
    digits = m6.group(1) if m6 else ""
    if not digits:
        return {"ok": False, "code": code_key, "holdings": [], "error": "code 格式错误"}
    try:
        import requests

        resp = requests.get(
            "https://fundf10.eastmoney.com/FundArchivesDatas.aspx",
            params={"type": "jjcc", "code": digits, "topline": max(5, min(int(top_n or 10), 20))},
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://fundf10.eastmoney.com/",
            },
            timeout=8,
        )
        resp.raise_for_status()
        text = resp.text
    except Exception as exc:  # noqa: BLE001 - 持仓拉取失败
        return {"ok": False, "code": code_key, "holdings": [], "error": str(exc)[:80]}
    m_date = _re.search(r"截止至：<font class='px12'>([^<]+)</font>", text)
    report_date = m_date.group(1).strip() if m_date else ""
    rows = _re.findall(
        r"<td><a href='//quote\.eastmoney\.com/[^']*'>(\d{5,6})</a></td>"
        r"<td class='tol'><a[^>]*>([^<]+)</a></td>.*?<td class='tor'>([\d.]+)%",
        text,
        _re.S,
    )
    holdings: list[dict[str, Any]] = []
    seen: set[str] = set()
    for h_code, h_name, h_pct in rows:
        if h_code in seen:
            continue
        seen.add(h_code)
        try:
            pct = float(h_pct)
        except (TypeError, ValueError):
            continue
        holdings.append(
            {"code": h_code, "name": h_name.strip(), "weight_pct": pct}
        )
    if not holdings:
        return {
            "ok": False,
            "code": code_key,
            "holdings": [],
            "error": f"{code_key} 无持仓数据 (非 ETF 或未披露)",
        }
    return {
        "ok": True,
        "code": code_key,
        "report_date": report_date,
        "holdings": holdings,
        "summary": (
            f"{code_key} 前十大持仓 (报告期 {report_date or '未知'}): "
            + "; ".join(f"{h['name']} {h['weight_pct']}%" for h in holdings[:5])
            + (" …" if len(holdings) > 5 else "")
        ),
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
    return {
        "ok": True,
        "code": code_key,
        "days": days,
        "count": len(out),
        "records": out,
    }


def get_capital_flow(
    trade_date: str = "",
    top_n: int = 10,
) -> dict[str, Any]:
    """读资金流缓存 (北向资金 Top 10 + 板块主力净流入 Top N), 只读不联网.

    整合进 Market Agent 的"资金面"分析 (Step 2 主力净流入 + 北向资金)。
    数据源:
    - local_cache/northbound_top10_{date}.json — 北向资金 Top 10 成交活跃
    - local_cache/sector_ranking_{date}.json — 已含板块涨跌幅,可作为资金代理

    参数:
        trade_date: 交易日 (YYYY-MM-DD, 默认今天)
        top_n: 板块资金流 Top N (默认 10, 上限 30)

    返回: {"ok", "trade_date", "northbound": [...], "sector_flow": [...], "summary": str}
    数据不足 → ok=False + 明确 error (不抛异常, 圆桌容错)。
    """
    from ..data_agent.local_cache import get_cached_northbound_top10
    from ..data_agent.trading_calendar import resolve_market_trade_date

    td = resolve_market_trade_date(trade_date or _today_iso())
    top_n = max(1, min(int(top_n or 10), 30))

    out: dict[str, Any] = {
        "ok": True,
        "trade_date": td,
        "northbound": [],
        "sector_flow": [],
        "summary": "",
    }

    # 1) 北向资金 Top 10
    try:
        nb_rows = get_cached_northbound_top10(td)
        for r in nb_rows[:top_n]:
            if not isinstance(r, dict):
                continue
            out["northbound"].append(
                {
                    "code": str(r.get("code") or ""),
                    "name": str(r.get("name") or ""),
                    "net_buy": r.get("net_buy") or r.get("net_buy_amount"),
                    "turnover": r.get("turnover") or r.get("amount"),
                    "change_pct": r.get("change_pct") or r.get("pct_chg"),
                }
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("get_cached_northbound_top10(%s) failed: %s", td, exc)
        out["northbound_error"] = f"北向缓存缺失/异常: {str(exc)[:120]}"

    # 2) 板块资金代理: 用 sector_ranking 的涨跌幅作为资金关注度代理
    #    (没有真正的"主力净流入"分位数据时, 用涨幅排序作为代理)
    try:
        from ..data_agent.local_cache import LocalCache

        cache_dir = LocalCache().cache_dir
        path = cache_dir / f"sector_ranking_{td}.json"
        if path.exists():
            rows = json.loads(path.read_text("utf-8"))
            for r in rows[:top_n]:
                if not isinstance(r, dict):
                    continue
                out["sector_flow"].append(
                    {
                        "sector": str(r.get("sector_name") or r.get("name") or "-"),
                        "change_pct": r.get("change_pct"),
                        "strength_score": r.get("strength_score"),
                        "rank": r.get("rank"),
                    }
                )
    except Exception as exc:  # noqa: BLE001
        logger.debug("get_capital_flow sector ranking failed: %s", exc)
        out["sector_flow_error"] = f"板块资金流缓存缺失: {str(exc)[:120]}"

    if not out["northbound"] and not out["sector_flow"]:
        return {
            "ok": False,
            "trade_date": td,
            "error": "资金流数据全部缺失 (北向 + 板块)",
        }

    # 3) 摘要 (供 LLM 快速读取)
    nb_count = len(out["northbound"])
    sec_count = len(out["sector_flow"])
    top_sector = out["sector_flow"][0] if out["sector_flow"] else None
    top_nb = out["northbound"][0] if out["northbound"] else None
    parts = [f"北向 Top {nb_count} 条" if nb_count else "北向缺失"]
    if top_nb:
        parts.append(
            f"北向首位={top_nb.get('name') or top_nb.get('code') or '-'} "
            f"(净买 {top_nb.get('net_buy', 'N/A')})"
        )
    parts.append(f"板块 {sec_count} 条" if sec_count else "板块缺失")
    if top_sector:
        parts.append(
            f"板块首位={top_sector.get('sector', '-')} "
            f"({top_sector.get('change_pct', 'N/A')}%)"
        )
    out["summary"] = " | ".join(parts)
    return out


def get_moneyflow(
    trade_date: str = "",
    top_n: int = 20,
) -> dict[str, Any]:
    """板块级主力净流入 Top N (东财 push2delay, 本地缓存优先).

    2026-08-12: 补齐"板块资金 vs 板块涨幅"对位字段 — 用户问"资金流入但
    板块没涨"这类背离筛选问题时, Market Agent / divergence atom 需要真实
    的板块级主力净流入 (而不是把涨跌幅当资金代理)。

    数据链: local_cache/moneyflow_{trade_date}.json (build_cache 落盘)
    → 在线兜底 get_moneyflow_eastmoney (push2delay 免费无 key)。

    返回: {"ok", "trade_date", "items": [{sector, change_pct, net_inflow_main,
    net_inflow_ratio, rank, ...}], "summary"}
    数据不足 → ok=False + 明确 error (圆桌容错, 不抛异常)。
    """
    from ..data_agent.trading_calendar import resolve_market_trade_date
    from ..data_agent.vendor_router import route_to_vendor

    td = resolve_market_trade_date(trade_date or _today_iso())
    top_n = max(1, min(int(top_n or 20), 100))

    # 1) 本地缓存优先 (build_cache 落盘, 离线可复现) — vendor 链自动按优先级选
    rows: list[dict[str, Any]] = []
    try:
        rows = list(
            route_to_vendor("get_moneyflow", trade_date=td, top_n=top_n) or []
        )
    except Exception as exc:  # noqa: BLE001 - 缓存缺失走在线
        logger.debug("get_moneyflow local_cache failed: %s", exc)
    if not rows:
        # 2) 在线兜底 (东财 push2delay/push2, 免费无 key)
        try:
            rows = list(route_to_vendor("get_moneyflow", top_n=top_n) or [])
        except Exception as exc:  # noqa: BLE001 - 圆桌容错
            logger.debug("get_moneyflow eastmoney failed: %s", exc)
            return {
                "ok": False,
                "trade_date": td,
                "error": f"板块资金流缺失 (缓存 + 在线均失败): {str(exc)[:120]}",
            }
    if not rows:
        return {"ok": False, "trade_date": td, "error": "板块资金流数据为空"}
    items = [dict(r) for r in rows[:top_n]]
    top = items[0]
    parts = [
        f"板块 {len(items)} 条",
        f"首位={top.get('sector', '-')} 主力净流入 "
        f"{top.get('net_inflow_main', 0) / 1e8:+.2f}亿 "
        f"涨幅 {top.get('change_pct', 0):+.2f}%",
    ]
    return {
        "ok": True,
        "trade_date": td,
        "items": items,
        "summary": " | ".join(parts),
    }


def get_sector_rotation(
    trade_date: str = "",
    lookback_days: int = 5,
    top_n: int = 10,
) -> dict[str, Any]:
    """读近 N 日板块排名缓存, 计算板块轮动 (Market Agent Step 3 专属).

    板块轮动 = 同一板块在 1/3/5 日的连续领涨/领跌天数 + 累计涨跌幅。
    帮助识别:
    - 持续主线 (5 日累计 +X%, 3 日仍在 Top 10)
    - 新晋主线 (1 日新进 Top 10, 5 日未在)
    - 退潮 (前几日 Top 10, 当日跌出)

    数据源: local_cache/sector_ranking_{date}.json, 离线只读。

    参数:
        trade_date: 截止交易日 (默认今天, 取近 N 日)
        lookback_days: 回溯天数 (默认 5, 上限 20)
        top_n: 每天取 Top N (默认 10, 上限 30)

    返回: {
        "ok", "trade_date", "days_covered", "leaders": [
            {sector, days_in_top, total_change_pct, is_new, is_exiting}
        ],
        "summary": str
    }
    """
    from ..data_agent.local_cache import LocalCache
    from ..data_agent.trading_calendar import resolve_market_trade_date
    from datetime import date as _date, timedelta as _td

    td = resolve_market_trade_date(trade_date or _today_iso())
    lookback = max(2, min(int(lookback_days or 5), 20))
    top_n = max(3, min(int(top_n or 10), 30))

    cache_dir = LocalCache().cache_dir

    # 加载近 N 日板块排名 (容错: 缺失日跳过).
    # 2026-08-10 (用户反馈): 纯日历回溯 (range(lookback)) 会把周末/未构建日
    # 全算进窗口 → 缓存稀疏时凑不够 2 日就报"数据不足"。改为跳过缺失日、
    # 放宽到 lookback*4 个自然日窗口, 凑够 lookback 个有效日 (没有周末数据
    # 就用前几天的交易日数据)。
    daily: list[tuple[str, list[str]]] = []
    missing_dates: list[str] = []
    base = _date.fromisoformat(td)
    day = base
    max_window = lookback * 4
    while len(daily) < lookback and (base - day).days <= max_window:
        day_iso = day.isoformat()
        path = cache_dir / f"sector_ranking_{day_iso}.json"
        if not path.exists():
            missing_dates.append(day_iso)
            day -= _td(days=1)
            continue
        try:
            rows = json.loads(path.read_text("utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            missing_dates.append(day_iso)
            logger.debug("sector_ranking parse failed for %s: %s", day_iso, exc)
            day -= _td(days=1)
            continue
        if not isinstance(rows, list):
            missing_dates.append(day_iso)
            day -= _td(days=1)
            continue
        top_sectors = [
            str(r.get("sector_name") or r.get("name") or "").strip()
            for r in rows[:top_n]
            if isinstance(r, dict) and (r.get("sector_name") or r.get("name"))
        ]
        if top_sectors:
            daily.append((day_iso, top_sectors))
        day -= _td(days=1)

    if len(daily) < 2:
        return {
            "ok": False,
            "trade_date": td,
            "days_covered": len(daily),
            "error": f"板块轮动数据不足: 仅 {len(daily)} 日有缓存, 至少需要 2 日",
            "missing_dates": missing_dates,
        }

    # 累加每个板块的累计涨跌幅 (基于 sector_ranking 的 change_pct 字段)
    cumulative: dict[str, float] = {}
    days_in_top: dict[str, int] = {}
    last_seen_idx: dict[str, int] = {}
    for i, (_day, sectors) in enumerate(daily):
        # 倒序遍历 (最近的在最前), 但累计从最早开始算
        for rank, sec in enumerate(sectors):
            if not sec or sec == "-":
                continue
            days_in_top[sec] = days_in_top.get(sec, 0) + 1
            if sec not in last_seen_idx:
                last_seen_idx[sec] = i

    # 累计涨跌幅: 用 sector_ranking 的 change_pct 加总
    for _day, _sectors in daily:
        path = cache_dir / f"sector_ranking_{_day}.json"
        try:
            rows = json.loads(path.read_text("utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for r in rows:
            if not isinstance(r, dict):
                continue
            sec = str(r.get("sector_name") or r.get("name") or "").strip()
            if not sec or sec not in days_in_top:
                continue
            try:
                cumulative[sec] = cumulative.get(sec, 0.0) + float(
                    r.get("change_pct") or 0
                )
            except (TypeError, ValueError):
                pass

    # 最新一天的 Top N (用于识别主线/新晋/退潮)
    latest_top = set(daily[0][1]) if daily else set()
    prior_top = set()
    for _day, sectors in daily[1:]:
        prior_top.update(sectors)
    all_sectors = set(days_in_top.keys())

    leaders: list[dict[str, Any]] = []
    for sec in all_sectors:
        if not sec or sec == "-":
            continue
        leaders.append(
            {
                "sector": sec,
                "days_in_top": days_in_top[sec],
                "total_change_pct": round(cumulative.get(sec, 0.0), 2),
                "is_new": sec in latest_top and sec not in prior_top,
                "is_exiting": sec in prior_top and sec not in latest_top,
            }
        )

    # 排序: 连续领涨天数降序 → 累计涨跌幅降序
    leaders.sort(key=lambda x: (-x["days_in_top"], -x["total_change_pct"]))
    leaders = leaders[:top_n]

    # 摘要
    persistent = [item for item in leaders if item["days_in_top"] >= 3]
    newcomers = [item for item in leaders if item["is_new"]]
    exiters = [item for item in leaders if item["is_exiting"]]
    summary_parts = [
        f"覆盖 {len(daily)} 日 (缺 {len(missing_dates)} 日)",
        f"主线 {len(persistent)} 个 (≥3 日连涨)",
    ]
    if newcomers:
        summary_parts.append(
            f"新晋: {','.join(item['sector'] for item in newcomers[:3])}"
        )
    if exiters:
        summary_parts.append(
            f"退潮: {','.join(item['sector'] for item in exiters[:3])}"
        )
    if leaders:
        top1 = leaders[0]
        summary_parts.append(
            f"Top1 {top1['sector']} 累计 {top1['total_change_pct']:+.2f}% "
            f"连涨 {top1['days_in_top']} 日"
        )

    return {
        "ok": True,
        "trade_date": td,
        "days_covered": len(daily),
        "missing_dates": missing_dates,
        "leaders": leaders,
        "summary": " | ".join(summary_parts),
    }
