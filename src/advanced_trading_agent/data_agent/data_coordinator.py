"""DataCoordinator — 确定性数据新鲜度控制器.

统一裁决"要什么数据、够不够新、要不要刷新", 替代散落在 ``web/console.py``
各处的缓存刷新决策 (``_ensure_market_hotspot_cache`` / ``_collect_data`` /
``api_cache_refresh`` 等)。刷新一律复用 ``build_cache`` / ``local_cache``
的现成原语, 本模块**不直连供应商** (它们内部已收口 ``route_to_vendor``)。

设计约束 (2026-08-06 与用户确认):
- 新鲜度判断是**确定性规则**, 不是 LLM。
- 编排层预取: 圆桌启动前声明数据需求, 一次性取回, LLM 只读结果。
- 非阻塞: ``resolve`` 判定陈旧 → 后台线程刷新 → 立即返回当前缓存+状态。
- v1 范围: 控制器 + 接 web 四条路径 (market_hotspot / ticker / sector /
  api_cache_refresh); 批处理 ``DataAgent``、``graph/``、``tool_nodes/`` 不动。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..config import config
from .local_cache import LocalCache
from .trading_calendar import is_market_session, resolve_market_trade_date

logger = logging.getLogger(__name__)

# 与 core/cache_manager._CACHE_TTL 对齐, 消除"磁盘 LocalCache / CacheManager"
# 两层不一致 (market_data 15h / news 30min)。
DAILY_TTL_S = 3600 * 15
NEWS_TTL_S = 1800
ETF_SPOT_TTL_S = 900
FINANCIAL_TTL_S = 3600 * 24

# 刷新执行时按 (group, td) 去重的在飞标记。build_cache 非线程安全,
# 同一 (group, td) 只允许一个后台刷新线程。
_REFRESH_FLIGHT: dict[tuple[str, str], bool] = {}
_FLIGHT_LOCK = threading.Lock()

ProgressCb = Callable[[str, str, str], None]  # (ts, msg, level)


def _emit_progress(cb: ProgressCb | None, msg: str, level: str = "info") -> None:
    if cb is None:
        return
    try:
        cb(time.strftime("%Y-%m-%dT%H:%M:%S"), msg, level)
    except Exception:  # pragma: no cover - 进度回调必须容错
        pass


@dataclass(frozen=True)
class ArtifactPolicy:
    """一种本地缓存工件的刷新规则。

    mode:
      - ``static``  存在即可 (board_index / industry_map), 不存在则 missing。
      - ``eod``     文件名带 {trade_date}, 存在即视为新鲜 (收盘后刷一次)。
      - ``intraday``按文件 mtime + ttl 判定, 过期即 stale。
    """

    key: str
    mode: str
    ttl: float | None = None
    dated: bool = False  # 文件名带 {trade_date}: f"{key}_{date}.json"
    date_dir: bool = False  # 目录带 {trade_date}: f"{key}/{date}/"
    required: bool = True


ARTIFACT_POLICY: dict[str, ArtifactPolicy] = {
    "board_index": ArtifactPolicy("board_index", "static", required=True),
    "industry_map": ArtifactPolicy("industry_map", "static", required=False),
    "sector_ranking": ArtifactPolicy(
        "sector_ranking", "eod", dated=True, required=True
    ),
    "sector_cache": ArtifactPolicy("sector_cache", "eod", dated=True, required=False),
    "hot_sector_constituents": ArtifactPolicy(
        "hot_sector_constituents", "eod", dated=True, required=False
    ),
    "dragon_tiger": ArtifactPolicy("dragon_tiger", "eod", dated=True, required=True),
    "limit_up": ArtifactPolicy("limit_up", "eod", dated=True, required=True),
    "northbound_top10": ArtifactPolicy(
        "northbound_top10", "eod", dated=True, required=True
    ),
    "risk": ArtifactPolicy("risk", "eod", dated=True, required=True),
    "short_term_signals": ArtifactPolicy(
        "short_term_signals", "eod", dated=True, required=False
    ),
    # 逐 ticker, 存在 + manifest end_date 覆盖 + mtime TTL
    "daily": ArtifactPolicy("daily", "intraday", ttl=DAILY_TTL_S, required=True),
    "news": ArtifactPolicy(
        "news", "intraday", ttl=NEWS_TTL_S, date_dir=True, required=False
    ),
    "sector_news": ArtifactPolicy(
        "sector_news", "intraday", ttl=NEWS_TTL_S, date_dir=True, required=False
    ),
    "etf_spot": ArtifactPolicy(
        "etf_spot", "intraday", ttl=ETF_SPOT_TTL_S, dated=True, required=False
    ),
    "etf_daily": ArtifactPolicy(
        "etf_daily", "intraday", ttl=DAILY_TTL_S, required=False
    ),
    "financial": ArtifactPolicy(
        "financial", "intraday", ttl=FINANCIAL_TTL_S, required=False
    ),
    # 2026-08-12: 板块级主力净流入 (背离筛选) + 板块估值分位 —
    # 收盘后刷一次 (eod), 缺失不阻断 (在线兜底可用)。
    "moneyflow": ArtifactPolicy("moneyflow", "eod", dated=True, required=False),
    "sector_valuation": ArtifactPolicy(
        "sector_valuation", "eod", dated=True, required=False
    ),
}

# 刷新动作 kind → 所属 group (group 决定并发去重键)
_ACTION_GROUP = {
    "scan_cache": "market",
    "sector_cache": "market",
    "news_batch": "market",
    "etf_spot": "market",
    "daily_ticker": "daily",
}


@dataclass(frozen=True)
class ArtifactStatus:
    artifact: str
    state: str  # "fresh" | "stale" | "missing" | "static_ok"
    path: str = ""
    mtime: float | None = None
    ttl: float | None = None
    reason: str = ""
    started_refresh: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact": self.artifact,
            "state": self.state,
            "path": self.path,
            "mtime": self.mtime,
            "ttl": self.ttl,
            "reason": self.reason,
            "started_refresh": self.started_refresh,
        }


@dataclass
class Resolution:
    """``resolve`` 的非阻塞返回值: 当前缓存状态 + 后台刷新是否已启动。"""

    trade_date: str
    cache_dir: str
    statuses: list[ArtifactStatus] = field(default_factory=list)
    background_refresh_started: bool = False
    refresh_actions: list[tuple[str, ...]] = field(default_factory=list)
    readiness: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trade_date": self.trade_date,
            "cache_dir": self.cache_dir,
            "statuses": [s.to_dict() for s in self.statuses],
            "background_refresh_started": self.background_refresh_started,
            "refresh_actions": [list(a) for a in self.refresh_actions],
            "readiness": self.readiness,
        }


@dataclass
class RefreshReport:
    """``refresh`` 的同步返回值。"""

    trade_date: str
    refreshed: bool
    actions: list[tuple[str, ...]] = field(default_factory=list)
    cache_dir: str = ""
    detail: str = ""


def market_hotspot_needs() -> list[dict[str, Any]]:
    """市场热点圆桌的声明式数据需求。"""
    return [
        {"artifact": "board_index"},
        {"artifact": "industry_map"},
        {"artifact": "sector_ranking"},
        {"artifact": "sector_cache"},
        {"artifact": "hot_sector_constituents"},
        {"artifact": "dragon_tiger"},
        {"artifact": "limit_up"},
        {"artifact": "northbound_top10"},
        {"artifact": "risk"},
        {"artifact": "short_term_signals"},
        {"artifact": "news"},
        {"artifact": "sector_news"},
        {"artifact": "etf_spot"},
        # 2026-08-12: 板块级主力净流入 (背离筛选) + 板块估值分位
        # (Analysis/Risk 的 tier2.valuation_percentile) — 之前未声明导致
        # build_cache 不主动落盘。
        {"artifact": "moneyflow"},
        {"artifact": "sector_valuation"},
    ]


def ticker_needs(ticker: str) -> list[dict[str, Any]]:
    return [
        {"artifact": "daily", "ticker": ticker},
        {"artifact": "news", "ticker": ticker},
        {"artifact": "financial", "ticker": ticker},
    ]


def sector_needs() -> list[dict[str, Any]]:
    return [
        {"artifact": "board_index"},
        {"artifact": "sector_ranking"},
        {"artifact": "sector_cache"},
        {"artifact": "etf_spot"},
    ]


class DataCoordinator:
    """确定性数据新鲜度控制器。

    用法::

        coord = DataCoordinator()
        res = coord.resolve(market_hotspot_needs(), trade_date)   # 非阻塞
        # 陈旧工件 → 后台线程刷新; 立即返回当前缓存+状态
        report = coord.refresh(force_news=True)                    # 同步全量 (api_cache_refresh)
    """

    def __init__(self, cache_dir: str | Path | None = None) -> None:
        self.cache_dir = Path(
            cache_dir or (Path(config.get("results_dir")) / "local_cache")
        )

    # ------------------------------------------------------------------
    # 只读探针: freshness / _assess
    # ------------------------------------------------------------------
    def freshness(
        self, needs: list[dict[str, Any]], trade_date: str | None = None
    ) -> list[ArtifactStatus]:
        """纯只读: 逐工件判定状态, 不触发任何刷新。"""
        td = resolve_market_trade_date(trade_date)
        now = time.time()
        out: list[ArtifactStatus] = []
        for need in needs or []:
            key = str(need.get("artifact") or "")
            policy = ARTIFACT_POLICY.get(key)
            if not policy:
                continue
            paths = self._artifact_paths(policy, td, need)
            if not paths:
                continue
            out.append(self._assess(policy, paths, td, now, need))
        return out

    def _artifact_paths(
        self, policy: ArtifactPolicy, td: str, need: dict[str, Any]
    ) -> list[Path]:
        key = policy.key
        if key == "daily":
            ticker = str(need.get("ticker") or "")
            return (
                [self.cache_dir / "daily" / f"{ticker.replace('.', '_')}.parquet"]
                if ticker
                else []
            )
        if key == "etf_daily":
            ticker = str(need.get("ticker") or "")
            return (
                [
                    self.cache_dir
                    / "etf"
                    / "daily"
                    / f"{ticker.replace('.', '_')}.parquet"
                ]
                if ticker
                else []
            )
        if key == "etf_spot":
            return [self.cache_dir / "etf" / f"etf_spot_{td}.json"]
        if policy.date_dir:
            return [self.cache_dir / key / td]
        if policy.dated:
            return [self.cache_dir / f"{key}_{td}.json"]
        return [self.cache_dir / f"{key}.json"]

    def _assess(
        self,
        policy: ArtifactPolicy,
        paths: list[Path],
        td: str,
        now: float,
        need: dict[str, Any],
    ) -> ArtifactStatus:
        path = paths[0]
        if policy.mode == "static":
            if path.exists():
                return ArtifactStatus(
                    policy.key, "static_ok", path=str(path), reason="存在即可"
                )
            return ArtifactStatus(
                policy.key, "missing", path=str(path), reason="静态工件缺失"
            )

        if policy.mode == "eod":
            # 文件名带 {trade_date}, 存在即覆盖当日
            if path.exists():
                return ArtifactStatus(
                    policy.key,
                    "fresh",
                    path=str(path),
                    mtime=path.stat().st_mtime,
                    reason="当日缓存已就绪",
                )
            return ArtifactStatus(
                policy.key, "missing", path=str(path), reason="当日工件缺失"
            )

        # intraday: 目录取最新文件 mtime; 单文件取自身 mtime
        if path.is_dir():
            files = [p for p in path.glob("*.json") if p.name != "_cache_status.json"]
            if not files:
                return ArtifactStatus(
                    policy.key, "missing", path=str(path), reason="目录无数据文件"
                )
            mtime = max(p.stat().st_mtime for p in files)
            latest = max(files, key=lambda p: p.stat().st_mtime)
            path = latest
        else:
            if not path.exists():
                return ArtifactStatus(
                    policy.key, "missing", path=str(path), reason="文件不存在"
                )
            mtime = path.stat().st_mtime

        ttl = policy.ttl or DAILY_TTL_S
        # daily 额外校验 manifest 覆盖 (end_date >= td)
        if policy.key == "daily":
            covered = self._daily_covers(td, need)
            if not covered:
                return ArtifactStatus(
                    policy.key,
                    "missing",
                    path=str(path),
                    mtime=mtime,
                    ttl=ttl,
                    reason=f"日线未覆盖 {td}",
                )
        if now - mtime > ttl:
            age_min = int((now - mtime) // 60)
            return ArtifactStatus(
                policy.key,
                "stale",
                path=str(path),
                mtime=mtime,
                ttl=ttl,
                reason=f"已 {age_min} 分钟未更新 (>TTL {int(ttl // 60)} 分钟)",
            )
        return ArtifactStatus(
            policy.key,
            "fresh",
            path=str(path),
            mtime=mtime,
            ttl=ttl,
            reason="TTL 内新鲜",
        )

    def _daily_covers(self, td: str, need: dict[str, Any]) -> bool:
        ticker = str(need.get("ticker") or "")
        if not ticker:
            return False
        try:
            from .cache_manifest import CacheManifest

            entry = CacheManifest(self.cache_dir).get_daily(ticker)
            if entry and entry.end_date and entry.end_date >= td:
                return True
        except Exception:  # pragma: no cover - manifest 解析失败按不覆盖处理
            pass
        return False

    # ------------------------------------------------------------------
    # 非阻塞: resolve
    # ------------------------------------------------------------------
    def resolve(
        self,
        needs: list[dict[str, Any]],
        trade_date: str | None = None,
        *,
        on_progress: ProgressCb | None = None,
        include_readiness: bool = False,
        background: bool = True,
        refresh_exclude: set[str] | None = None,
    ) -> Resolution:
        """判定各工件状态; 陈旧/缺失 → 后台线程刷新 → 立即返回当前缓存+状态。

        ``background=False`` 时不启动线程, 只返回判定+刷新计划
        (供 SSE 进度流在 worker 线程里同步 ``run_plan``, 以保留细粒度进度)。
        ``refresh_exclude`` 排除某些动作 (如与 DataAgent 自身采集竞争的
        ``daily_ticker`` / ``scan_cache``), 仅保留安全动作后台预热。
        """
        td = resolve_market_trade_date(trade_date)
        statuses = self.freshness(needs, td)
        actions = self._plan_actions(statuses, td)
        if refresh_exclude:
            actions = [a for a in actions if a[0] not in refresh_exclude]
        started = False
        if background:
            started = self._start_background_refresh(actions, td, on_progress)
        readiness: dict[str, Any] = {}
        if include_readiness:
            try:
                from .cache_readiness import build_local_cache_readiness

                readiness = build_local_cache_readiness(td)
            except Exception as exc:  # pragma: no cover
                logger.debug("readiness failed: %s", exc)
        return Resolution(
            trade_date=td,
            cache_dir=str(self.cache_dir),
            statuses=statuses,
            background_refresh_started=started,
            refresh_actions=actions,
            readiness=readiness,
        )

    def run_plan(
        self,
        actions: list[tuple[str, ...]],
        trade_date: str | None,
        on_progress: ProgressCb | None = None,
    ) -> None:
        """同步执行刷新动作 (带 flight guard), 供 SSE worker 在自身线程调用。

        保留 build_cache 的细粒度日志进度 (worker 线程已注册到日志队列);
        同 (group, td) 已有刷新在飞时跳过该组动作, 避免双刷。
        """
        if not actions:
            return
        td = resolve_market_trade_date(trade_date)
        groups: dict[str, list[tuple[str, ...]]] = {}
        for action in actions:
            groups.setdefault(_ACTION_GROUP.get(action[0], "market"), []).append(action)
        acquired: list[tuple[str, str]] = []
        to_run: list[tuple[str, ...]] = []
        with _FLIGHT_LOCK:
            for group, group_actions in groups.items():
                key = (group, td)
                if _REFRESH_FLIGHT.get(key):
                    continue
                _REFRESH_FLIGHT[key] = True
                acquired.append(key)
                to_run.extend(group_actions)
        try:
            if to_run:
                self._execute_refresh(to_run, td, on_progress)
        finally:
            with _FLIGHT_LOCK:
                for key in acquired:
                    _REFRESH_FLIGHT.pop(key, None)

    def _plan_actions(
        self, statuses: list[ArtifactStatus], td: str
    ) -> list[tuple[str, ...]]:
        """把陈旧/缺失工件映射成去重后的刷新动作序列。

        非交易日: intraday 工件 (news/sector_news/etf_spot) 不再调度刷新
        (盘中数据休息日不会更新), eod/static 缺失仍补 (历史数据合理)。
        """
        actions: list[tuple[str, ...]] = []
        session = is_market_session()
        seen: set[tuple[str, ...]] = set()

        def _add(action: tuple[str, ...]) -> None:
            if action not in seen:
                seen.add(action)
                actions.append(action)

        for st in statuses:
            if st.state not in ("stale", "missing"):
                continue
            artifact = st.artifact
            if artifact in (
                "board_index",
                "industry_map",
                "sector_ranking",
                "hot_sector_constituents",
                "dragon_tiger",
                "limit_up",
                "northbound_top10",
                "risk",
                "short_term_signals",
                # 2026-08-12: 板块资金流 + 板块估值 — 由 build_cache 第 7.7/7.6 步采集。
                "moneyflow",
                "sector_valuation",
            ):
                _add(("scan_cache", td))
            elif artifact == "sector_cache":
                _add(("sector_cache", td))
            elif artifact in ("news", "sector_news"):
                if session or st.state == "missing":
                    _add(("news_batch", td))
            elif artifact == "daily":
                ticker = self._ticker_from_status(st)
                if ticker:
                    _add(("daily_ticker", td, ticker))
            elif artifact == "etf_spot":
                if session or st.state == "missing":
                    _add(("etf_spot", td))
        return actions

    @staticmethod
    def _ticker_from_status(st: ArtifactStatus) -> str:
        path = Path(st.path)
        return path.stem.replace("_", ".") if st.path else ""

    # ------------------------------------------------------------------
    # 后台刷新 + flight guard
    # ------------------------------------------------------------------
    def _start_background_refresh(
        self, actions: list[tuple[str, ...]], td: str, on_progress: ProgressCb | None
    ) -> bool:
        if not actions:
            return False
        grouped: dict[str, list[tuple[str, ...]]] = {}
        for action in actions:
            group = _ACTION_GROUP.get(action[0], "market")
            grouped.setdefault(group, []).append(action)
        started = False
        for group, group_actions in grouped.items():
            key = (group, td)
            with _FLIGHT_LOCK:
                if _REFRESH_FLIGHT.get(key):
                    continue
                _REFRESH_FLIGHT[key] = True
            started = True
            thread = threading.Thread(
                target=self._run_background,
                args=(group, td, group_actions, on_progress),
                daemon=True,
                name=f"data-coordinator-{group}-{td}",
            )
            thread.start()
        return started

    def _run_background(
        self,
        group: str,
        td: str,
        actions: list[tuple[str, ...]],
        on_progress: ProgressCb | None,
    ) -> None:
        key = (group, td)
        try:
            self._execute_refresh(actions, td, on_progress)
        except Exception as exc:  # pragma: no cover - 后台刷新必须容错
            logger.warning("data refresh %s failed: %s", key, exc)
            _emit_progress(on_progress, f"刷新失败: {exc}", "error")
        finally:
            with _FLIGHT_LOCK:
                _REFRESH_FLIGHT.pop(key, None)

    # ------------------------------------------------------------------
    # 同步: refresh (api_cache_refresh 全量)
    # ------------------------------------------------------------------
    def refresh(
        self,
        trade_date: str | None = None,
        *,
        force_news: bool = False,
        compute_signals: bool = True,
        days_back: int = 60,
        on_progress: ProgressCb | None = None,
    ) -> RefreshReport:
        """同步全量构建 (等价现有 ``api_cache_refresh`` 的 ``build()`` 语义)。"""
        td = resolve_market_trade_date(trade_date)
        from .build_cache import build

        _emit_progress(on_progress, "本地缓存构建/刷新", "info")
        build(
            trade_date=td,
            days_back=days_back,
            compute_signals=compute_signals,
            refresh_news=True,
            force_news=force_news,
        )
        _emit_progress(on_progress, "本地缓存构建完成", "info")
        return RefreshReport(
            trade_date=td,
            refreshed=True,
            actions=[("full_build", td)],
            cache_dir=str(self.cache_dir),
            detail=(
                f"build({td}) compute_signals={compute_signals} "
                f"force_news={force_news} days_back={days_back}"
            ),
        )

    # ------------------------------------------------------------------
    # 刷新引擎
    # ------------------------------------------------------------------
    def _execute_refresh(
        self, actions: list[tuple[str, ...]], td: str, on_progress: ProgressCb | None
    ) -> None:
        kinds = {a[0] for a in actions}
        if "scan_cache" in kinds:
            from .build_cache import ensure_scan_cache

            _emit_progress(on_progress, "行情/板块缓存补齐中 (gaps 重建)", "info")
            ensure_scan_cache(
                # 2026-08-08: compute_signals=True — web 刷新路径也生成短线信号
                # (可选通道, 缺失不触发 build, 靠 ensure_scan_cache 无 gap 时轻量补算)
                td,
                compute_signals=True,
                require_news=False,
                refresh_news=False,
            )
        if "sector_cache" in kinds:
            _emit_progress(on_progress, "板块原始缓存构建中", "info")
            LocalCache(self.cache_dir).ensure_sector_data(td)
        if "news_batch" in kinds:
            from .build_cache import _cache_batch_news

            _emit_progress(on_progress, "新闻缓存刷新中 (去旧闻加量)", "info")
            _cache_batch_news(self.cache_dir, td, force=True)
        if "daily_ticker" in kinds:
            cache = LocalCache(self.cache_dir)
            for action in actions:
                if action[0] != "daily_ticker":
                    continue
                _, _, ticker = action
                _emit_progress(on_progress, f"日线补数据: {ticker}", "info")
                cache.ensure_daily_data(ticker, end_date=td)
        # etf_spot: 真正接上采集 — route_to_vendor("get_etf_spot") 走
        # local_cache 优先 (有则秒读) → akshare 全市场快照兜底 (内部
        # save_cached_etf_spot 落盘, 合并写入不覆盖)。2026-08-13 修复:
        # 原实现只有注释 (v1 不自动刷新), 导致 DataCoordinator 判定
        # etf_spot stale/missing 后调度了刷新动作却什么都不做 — 圆桌
        # SectorETFSelector 只能等 build 全量预拉。
        if "etf_spot" in kinds:
            _emit_progress(on_progress, "ETF 快照刷新中 (akshare 兜底)", "info")
            try:
                from .vendor_router import route_to_vendor

                rows = route_to_vendor("get_etf_spot", trade_date=td) or []
                _emit_progress(
                    on_progress, f"ETF 快照刷新完成 ({len(rows)} 只)", "info"
                )
            except Exception as exc:  # pragma: no cover - best-effort
                logger.warning("etf_spot refresh failed (best-effort): %s", exc)


__all__ = [
    "DataCoordinator",
    "Resolution",
    "RefreshReport",
    "ArtifactStatus",
    "ArtifactPolicy",
    "ARTIFACT_POLICY",
    "market_hotspot_needs",
    "ticker_needs",
    "sector_needs",
]
