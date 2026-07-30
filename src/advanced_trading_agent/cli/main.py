"""Top-level CLI dispatch for ``python -m advanced_trading_agent.main``.

Structure
---------
Subcommand mode (preferred)::

    python -m advanced_trading_agent.main analyze --ticker 000001.SZ --date 2026-07-10
    python -m advanced_trading_agent.main scan --top-n 10 --date 2026-07-10
    python -m advanced_trading_agent.main ask "新能源汽车怎么样"
    python -m advanced_trading_agent.main sector-etf scan --top-n 8
    python -m advanced_trading_agent.main sector-etf analyze --sector 半导体
    python -m advanced_trading_agent.main sector-etf watchlist
    python -m advanced_trading_agent.main review --price-file prices.csv
    python -m advanced_trading_agent.main data refresh --days 60
    python -m advanced_trading_agent.main data full-analysis --ticker 000001.SZ
    python -m advanced_trading_agent.main portfolio backtest --signals-file s.csv --price-file p.csv
    python -m advanced_trading_agent.main strategy audit-list
    python -m advanced_trading_agent.main strategy audit-approve --id ... --action approve

Legacy flag mode (backward compatible, prints deprecation warning)::

    python -m advanced_trading_agent.main --ticker 000001.SZ --date 2026-07-10
    python -m advanced_trading_agent.main --ask "..."

Entry point
-----------
The ``trading-agent`` console script defined in ``pyproject.toml`` points at
``advanced_trading_agent.main:main``. We keep that import path stable by
re-exporting :func:`main` from this module.
"""
from __future__ import annotations

import argparse
import logging
import sys

from ._common import setup_logging
from .analyze import analyze_batch, analyze_single, run_full_data_analysis
from .ask import ask_llm
from .data import (
    data_source_health_report,
    refresh_etf_data_cache,
    refresh_local_cache,
    run_standalone_data_agent,
)
from .portfolio import backtest_portfolio
from .review import review_memory
from .scan import scan_and_analyze
from .sector_etf import (
    analyze_sector_etf,
    analyze_sector_etf_watchlist,
    scan_sector_etfs,
)
from .strategy import audit_strategy_proposal, list_strategy_audit_queue

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Argument parsers
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Construct the full argparse tree. Exposed for tests."""
    parser = argparse.ArgumentParser(
        prog="trading-agent",
        description="板块 ETF 观察池分析系统",
    )
    # Make --date available to every subcommand; subcommand modules may use it.
    parser.add_argument("--date", "-d", help="交易日 (默认今天)")

    sub = parser.add_subparsers(dest="command", help="子命令 (推荐使用)")

    # analyze
    p_analyze = sub.add_parser("analyze", help="分析单个标的")
    p_analyze.add_argument("--ticker", required=True)
    p_analyze.add_argument("--debug", action="store_true")
    p_analyze.add_argument("--skip-backtest", action="store_true")
    p_analyze.set_defaults(_handler=_cmd_analyze)

    p_batch = sub.add_parser("analyze-batch", help="批量分析 ticker 列表")
    p_batch.add_argument("--file", required=True, help="ticker 列表文件, 每行一个")
    p_batch.add_argument("--max-workers", type=int, default=4)
    p_batch.add_argument("--debug", action="store_true")
    p_batch.add_argument("--skip-backtest", action="store_true")
    p_batch.set_defaults(_handler=_cmd_analyze_batch)

    # scan
    p_scan = sub.add_parser("scan", help="市场热点扫描 + 逐标深度分析")
    p_scan.add_argument("--top-n", type=int, default=10)
    p_scan.add_argument("--debug", action="store_true")
    p_scan.add_argument("--skip-backtest", action="store_true")
    p_scan.add_argument("--force", "-f", action="store_true")
    p_scan.add_argument("--no-refresh-cache", action="store_true")
    p_scan.set_defaults(_handler=_cmd_scan)

    # ask
    p_ask = sub.add_parser("ask", help="自然语言问答")
    p_ask.add_argument("question", help="问题文本")
    p_ask.add_argument("--debug", action="store_true")
    p_ask.add_argument("--no-conversation-memory", action="store_true")
    p_ask.set_defaults(_handler=_cmd_ask)

    # sector-etf
    p_se = sub.add_parser("sector-etf", help="板块 ETF 操作")
    se_sub = p_se.add_subparsers(dest="se_command", required=True)

    p_se_scan = se_sub.add_parser("scan", help="扫描板块并映射相关 ETF")
    p_se_scan.add_argument("--sector")
    p_se_scan.add_argument("--top-n", type=int, default=10)
    p_se_scan.add_argument("--force", action="store_true")
    p_se_scan.add_argument("--refresh-scan-cache", action="store_true")
    p_se_scan.set_defaults(_handler=_cmd_se_scan)

    p_se_analyze = se_sub.add_parser("analyze", help="分析指定板块")
    p_se_analyze.add_argument("--sector", required=True)
    p_se_analyze.add_argument("--no-conversation-memory", action="store_true")
    p_se_analyze.add_argument("--refresh-scan-cache", action="store_true")
    p_se_analyze.set_defaults(_handler=_cmd_se_analyze)

    p_se_wl = se_sub.add_parser("watchlist", help="批量生成板块 ETF 观察池")
    p_se_wl.add_argument("--max-roundtable-sectors", type=int, default=5)
    p_se_wl.add_argument("--no-conversation-memory", action="store_true")
    p_se_wl.add_argument("--force", action="store_true")
    p_se_wl.add_argument("--refresh-scan-cache", action="store_true")
    p_se_wl.add_argument("--json", action="store_true")
    p_se_wl.set_defaults(_handler=_cmd_se_watchlist)

    # review
    p_review = sub.add_parser("review", help="复盘/反思")
    p_review.add_argument("--price-file")
    p_review.add_argument("--daily", action="store_true", help="运行每日复盘任务")
    p_review.set_defaults(_handler=_cmd_review)

    # data
    p_data = sub.add_parser("data", help="数据相关操作")
    data_sub = p_data.add_subparsers(dest="data_command", required=True)

    p_d_refresh = data_sub.add_parser("refresh", help="刷新本地缓存")
    p_d_refresh.add_argument("--output-dir")
    p_d_refresh.add_argument("--cache-days", type=int, default=60)
    p_d_refresh.add_argument("--force-news", action="store_true")
    p_d_refresh.set_defaults(_handler=_cmd_data_refresh)

    p_d_etf = data_sub.add_parser("refresh-etf", help="刷新 ETF 缓存")
    p_d_etf.add_argument("--etf-code", action="append", default=[])
    p_d_etf.add_argument("--etf-daily-limit", type=int, default=20)
    p_d_etf.set_defaults(_handler=_cmd_data_refresh_etf)

    p_d_health = data_sub.add_parser("health", help="数据源健康度报告")
    p_d_health.set_defaults(_handler=_cmd_data_health)

    p_d_sa = data_sub.add_parser("standalone", help="仅运行 DataAgent")
    p_d_sa.add_argument("--ticker", required=True)
    p_d_sa.add_argument("--start-date")
    p_d_sa.add_argument("--end-date")
    p_d_sa.add_argument("--output-dir")
    p_d_sa.add_argument("--news-keyword")
    p_d_sa.add_argument("--no-llm-news-filter", action="store_true")
    p_d_sa.add_argument("--llm-data-review", action="store_true")
    p_d_sa.add_argument("--no-news-full-text", action="store_true")
    p_d_sa.set_defaults(_handler=_cmd_data_standalone)

    p_d_full = data_sub.add_parser("full-analysis", help="采集 + 完整分析, 返回 JSON")
    p_d_full.add_argument("--ticker", required=True)
    p_d_full.add_argument("--start-date")
    p_d_full.add_argument("--end-date")
    p_d_full.add_argument("--output-dir")
    p_d_full.add_argument("--react-planner", action="store_true")
    p_d_full.add_argument("--news-keyword")
    p_d_full.add_argument("--sector")
    p_d_full.add_argument("--no-llm-news-filter", action="store_true")
    p_d_full.add_argument("--llm-data-review", action="store_true")
    p_d_full.add_argument("--no-news-full-text", action="store_true")
    p_d_full.add_argument("--skip-backtest", action="store_true")
    p_d_full.add_argument("--lookback-days", type=int, default=90)
    p_d_full.set_defaults(_handler=_cmd_data_full)

    # portfolio
    p_port = sub.add_parser("portfolio", help="组合回测")
    p_port_sub = p_port.add_subparsers(dest="portfolio_command", required=True)
    p_port_bt = p_port_sub.add_parser("backtest", help="运行观察池组合回测")
    p_port_bt.add_argument("--signals-file", required=True)
    p_port_bt.add_argument("--price-file", required=True)
    p_port_bt.set_defaults(_handler=_cmd_portfolio_backtest)

    # strategy
    p_strat = sub.add_parser("strategy", help="策略审计")
    strat_sub = p_strat.add_subparsers(dest="strategy_command")
    p_strat_list = strat_sub.add_parser("audit-list", help="查看审计队列")
    p_strat_list.set_defaults(_handler=_cmd_strategy_list)
    p_strat_ap = strat_sub.add_parser("audit-approve", help="审批一条提案")
    p_strat_ap.add_argument("--id", dest="proposal_id", required=True)
    p_strat_ap.add_argument(
        "--action", choices=["approve", "reject"], required=True,
    )
    p_strat_ap.add_argument("--reviewer", default="human_required")
    p_strat_ap.add_argument("--comment", default="")
    p_strat_ap.set_defaults(_handler=_cmd_strategy_approve)

    return parser


# ---------------------------------------------------------------------------
# Subcommand handlers
# ---------------------------------------------------------------------------


def _cmd_analyze(args: argparse.Namespace) -> str:
    return analyze_single(
        args.ticker,
        trade_date=args.date,
        debug=args.debug,
        skip_backtest=args.skip_backtest,
    )


def _cmd_analyze_batch(args: argparse.Namespace) -> str:
    reports = analyze_batch(
        args.file,
        debug=args.debug,
        max_workers=args.max_workers,
        skip_backtest=args.skip_backtest,
    )
    # analyze_batch writes its own summary; return empty so we don't double-print.
    return ""


def _cmd_scan(args: argparse.Namespace) -> str:
    return scan_and_analyze(
        top_n=args.top_n,
        trade_date=args.date,
        debug=args.debug,
        skip_backtest=args.skip_backtest,
        force=args.force,
        refresh_cache=not args.no_refresh_cache,
    )


def _cmd_ask(args: argparse.Namespace) -> str:
    return ask_llm(
        args.question,
        trade_date=args.date,
        debug=args.debug,
        store_memory=not args.no_conversation_memory,
    )


def _cmd_se_scan(args: argparse.Namespace) -> str:
    return scan_sector_etfs(
        args.date,
        sector=args.sector,
        top_n=args.top_n,
        force=args.force,
        refresh_cache=args.refresh_scan_cache,
    )


def _cmd_se_analyze(args: argparse.Namespace) -> str:
    return analyze_sector_etf(
        args.sector,
        args.date,
        question=f"{args.sector}板块是否适合买ETF？",
        store_memory=not args.no_conversation_memory,
        refresh_cache=args.refresh_scan_cache,
    )


def _cmd_se_watchlist(args: argparse.Namespace) -> str:
    return analyze_sector_etf_watchlist(
        args.date,
        max_roundtable_sectors=min(args.max_roundtable_sectors, 8),
        store_memory=not args.no_conversation_memory,
        force=args.force,
        json_output=args.json,
        refresh_cache=args.refresh_scan_cache,
    )


def _cmd_review(args: argparse.Namespace) -> str:
    if args.daily:
        from ..backtest.scheduler import run_daily_review
        return run_daily_review(price_file=args.price_file, as_of=args.date).report
    return review_memory(price_file=args.price_file, as_of=args.date)


def _cmd_data_refresh(args: argparse.Namespace) -> str:
    return refresh_local_cache(
        args.date,
        output_dir=args.output_dir,
        cache_days=args.cache_days,
        force_news=args.force_news,
    )


def _cmd_data_refresh_etf(args: argparse.Namespace) -> str:
    return refresh_etf_data_cache(
        args.date,
        etf_codes=args.etf_code or None,
        daily_limit=args.etf_daily_limit,
    )


def _cmd_data_health(args: argparse.Namespace) -> str:
    return data_source_health_report(args.date)


def _cmd_data_standalone(args: argparse.Namespace) -> str:
    return run_standalone_data_agent(
        args.ticker,
        trade_date=args.date,
        start_date=args.start_date,
        end_date=args.end_date,
        output_dir=args.output_dir,
        news_keyword=args.news_keyword,
        use_llm_news_filter=not args.no_llm_news_filter,
        use_llm_data_review=args.llm_data_review,
        fetch_news_full_text=not args.no_news_full_text,
    )


def _cmd_data_full(args: argparse.Namespace) -> str:
    return run_full_data_analysis(
        args.ticker,
        trade_date=args.date,
        start_date=args.start_date,
        end_date=args.end_date,
        output_dir=args.output_dir,
        use_react_planner=args.react_planner,
        news_keyword=args.news_keyword,
        sector_keyword=args.sector,
        use_llm_news_filter=not args.no_llm_news_filter,
        use_llm_data_review=args.llm_data_review,
        fetch_news_full_text=not args.no_news_full_text,
        skip_backtest=args.skip_backtest,
        lookback_days=args.lookback_days,
        compact=True,
    )


def _cmd_portfolio_backtest(args: argparse.Namespace) -> str:
    return backtest_portfolio(args.signals_file, args.price_file)


def _cmd_strategy_list(args: argparse.Namespace) -> str:
    return list_strategy_audit_queue()


def _cmd_strategy_approve(args: argparse.Namespace) -> str:
    return audit_strategy_proposal(
        args.proposal_id,
        action=args.action,
        reviewer=args.reviewer,
        comment=args.comment,
    )


# ---------------------------------------------------------------------------
# Legacy flag-based parser (backward compatibility)
# ---------------------------------------------------------------------------


def _build_legacy_parser() -> argparse.ArgumentParser:
    """Re-create the original flag-based CLI as a fallback for old scripts.

    Dispatched to the same handlers as the subcommand parser. Use is detected
    by the absence of any subcommand positional on argv.
    """
    parser = argparse.ArgumentParser(
        prog="trading-agent-legacy",
        description="(Legacy flag-based CLI. Prefer subcommand syntax.)",
    )
    parser.add_argument("--date", "-d")
    parser.add_argument("--ask", "-a")
    parser.add_argument("--ticker")
    parser.add_argument("--batch")
    parser.add_argument("--review", action="store_true")
    parser.add_argument("--daily-review", action="store_true")
    parser.add_argument("--refresh-cache", action="store_true")
    parser.add_argument("--refresh-etf-cache", action="store_true")
    parser.add_argument("--data-health", action="store_true")
    parser.add_argument("--sector-etf-scan", action="store_true")
    parser.add_argument("--sector-etf-analyze", action="store_true")
    parser.add_argument("--sector")
    parser.add_argument("--no-conversation-memory", action="store_true")
    parser.add_argument("--etf-code", action="append", default=[])
    parser.add_argument("--etf-daily-limit", type=int, default=20)
    parser.add_argument("--force-news", action="store_true")
    parser.add_argument("--cache-days", type=int, default=60)
    parser.add_argument("--portfolio-backtest", action="store_true")
    parser.add_argument("--full-analysis", action="store_true")
    parser.add_argument("--lookback-days", type=int, default=90)
    parser.add_argument("--react-planner", action="store_true")
    parser.add_argument("--strategy-audit", action="store_true")
    parser.add_argument("--audit-proposal-id")
    parser.add_argument("--audit-action", choices=["approve", "reject"])
    parser.add_argument("--reviewer", default="human_required")
    parser.add_argument("--audit-comment", default="")
    parser.add_argument("--price-file")
    parser.add_argument("--signals-file")
    parser.add_argument("--start-date")
    parser.add_argument("--end-date")
    parser.add_argument("--output-dir")
    parser.add_argument("--news-keyword")
    parser.add_argument("--no-llm-news-filter", action="store_true")
    parser.add_argument("--llm-data-review", action="store_true")
    parser.add_argument("--no-news-full-text", action="store_true")
    parser.add_argument("--skip-backtest", action="store_true")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--scan-top-n", type=int, default=10)
    parser.add_argument("--no-refresh-cache", action="store_true")
    parser.add_argument("--refresh-scan-cache", action="store_true")
    parser.add_argument("--force", "-f", action="store_true")
    return parser


def _route_legacy(args: argparse.Namespace) -> str:
    """Map legacy flags onto the same handler functions used by the subcommand parser."""
    if args.ask:
        return ask_llm(
            args.ask, trade_date=args.date, debug=args.debug,
            store_memory=not args.no_conversation_memory,
        )
    if args.batch:
        analyze_batch(
            args.batch, debug=args.debug, skip_backtest=args.skip_backtest,
        )
        return ""
    if args.full_analysis:
        if not args.ticker:
            raise SystemExit("--full-analysis requires --ticker")
        return run_full_data_analysis(
            args.ticker, trade_date=args.date,
            start_date=args.start_date, end_date=args.end_date,
            output_dir=args.output_dir, use_react_planner=args.react_planner,
            news_keyword=args.news_keyword, sector_keyword=args.sector,
            use_llm_news_filter=not args.no_llm_news_filter,
            use_llm_data_review=args.llm_data_review,
            fetch_news_full_text=not args.no_news_full_text,
            skip_backtest=args.skip_backtest, lookback_days=args.lookback_days,
            compact=not args.json,
        )
    if args.review:
        return review_memory(price_file=args.price_file, as_of=args.date)
    if args.daily_review:
        from ..backtest.scheduler import run_daily_review
        return run_daily_review(price_file=args.price_file, as_of=args.date).report
    if args.data_health:
        return data_source_health_report(args.date)
    if args.refresh_cache:
        return refresh_local_cache(
            args.date, output_dir=args.output_dir,
            cache_days=args.cache_days, force_news=args.force_news,
        )
    if args.refresh_etf_cache:
        return refresh_etf_data_cache(
            args.date, etf_codes=args.etf_code or None,
            daily_limit=args.etf_daily_limit,
        )
    if args.sector_etf_scan:
        return scan_sector_etfs(
            args.date, sector=args.sector, top_n=args.scan_top_n,
            force=args.force, refresh_cache=args.refresh_scan_cache,
        )
    if args.sector_etf_analyze:
        if args.sector:
            return analyze_sector_etf(
                args.sector, args.date,
                question=f"{args.sector}板块是否适合买ETF？",
                store_memory=not args.no_conversation_memory,
                refresh_cache=args.refresh_scan_cache,
            )
        return analyze_sector_etf_watchlist(
            args.date,
            max_roundtable_sectors=min(args.scan_top_n, 8),
            store_memory=not args.no_conversation_memory,
            force=args.force, json_output=args.json,
            refresh_cache=args.refresh_scan_cache,
        )
    if args.portfolio_backtest:
        if not args.signals_file or not args.price_file:
            raise SystemExit("--portfolio-backtest requires --signals-file and --price-file")
        return backtest_portfolio(args.signals_file, args.price_file)
    if args.strategy_audit:
        if args.audit_proposal_id:
            if not args.audit_action:
                raise SystemExit("--audit-proposal-id requires --audit-action")
            return audit_strategy_proposal(
                args.audit_proposal_id, action=args.audit_action,
                reviewer=args.reviewer, comment=args.audit_comment,
            )
        return list_strategy_audit_queue()
    # Default behavior matches the original main.py: run watchlist.
    return analyze_sector_etf_watchlist(
        args.date, max_roundtable_sectors=8,
        store_memory=not args.no_conversation_memory,
        force=args.force, json_output=args.json,
        refresh_cache=args.refresh_scan_cache,
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Top-level entry point. Returns process exit code."""
    setup_logging()
    argv = list(sys.argv[1:] if argv is None else argv)

    # Heuristic: if the first non-flag token is a known subcommand, use the
    # new tree; otherwise fall back to the legacy flag parser. This keeps
    # every existing shell script working without modification.
    known_subcommands = {
        "analyze", "analyze-batch", "scan", "ask", "sector-etf",
        "review", "data", "portfolio", "strategy",
    }
    first_positional = next(
        (a for a in argv if not a.startswith("-")), None,
    )
    if first_positional in known_subcommands:
        parser = build_parser()
        args = parser.parse_args(argv)
        handler = getattr(args, "_handler", None)
        if handler is None:
            parser.print_help()
            return 0
        result = handler(args)
    else:
        if argv:
            print(
                "WARN: legacy flag-based CLI is deprecated and will be removed "
                "in v0.4.0. Run `trading-agent --help` to see the new subcommand "
                "syntax (analyze / scan / ask / sector-etf / review / data / "
                "portfolio / strategy).",
                file=sys.stderr,
            )
        legacy_parser = _build_legacy_parser()
        args = legacy_parser.parse_args(argv)
        result = _route_legacy(args)

    if result:
        print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
