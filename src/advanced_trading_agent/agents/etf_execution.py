"""ETF execution quality checks for Round 1 evidence.

The public seam is ``check_etf_execution(etf_code)``. Tests and offline
callers can pass metric snapshots through ``build_etf_execution_report`` so
the production function stays deterministic once the data payload is known.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Any, Literal

from ..config import config

DataStatus = Literal["ok", "degraded", "insufficient"]


@dataclass(frozen=True)
class ETFExecutionReport:
    """ETF executable-liquidity report consumed by the workflow node."""

    etf_code: str
    data_status: DataStatus
    reasons: list[str] = field(default_factory=list)
    data_dimensions_degraded: list[str] = field(default_factory=list)
    avg_daily_turnover_cny: float | None = None
    fund_size_cny: float | None = None
    tracking_error: float | None = None

    @property
    def neutral_triggered(self) -> bool:
        """Return whether this report should trigger the NEUTRAL path."""
        return self.data_status == "insufficient"

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly representation for audit state and fixtures."""
        return {
            "etf_code": self.etf_code,
            "data_status": self.data_status,
            "reasons": list(self.reasons),
            "data_dimensions_degraded": list(self.data_dimensions_degraded),
            "avg_daily_turnover_cny": self.avg_daily_turnover_cny,
            "fund_size_cny": self.fund_size_cny,
            "tracking_error": self.tracking_error,
            "neutral_triggered": self.neutral_triggered,
        }


def _thresholds() -> dict[str, float]:
    defaults = {
        "min_avg_daily_turnover_cny": 50_000_000.0,
        "min_fund_size_cny": 100_000_000.0,
        "max_tracking_error": 0.005,
    }
    configured = config.get("etf_execution_thresholds", {}) or {}
    return {key: float(configured.get(key, value)) for key, value in defaults.items()}


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        if math.isnan(float(value)):
            return None
        return float(value)
    text = str(value).strip().replace(",", "").replace("，", "")
    if not text or text in {"-", "—", "None", "nan"}:
        return None
    multiplier = 1.0
    if text.endswith("亿元"):
        multiplier = 100_000_000.0
        text = text[:-2]
    elif text.endswith("亿"):
        multiplier = 100_000_000.0
        text = text[:-1]
    elif text.endswith("万元"):
        multiplier = 10_000.0
        text = text[:-2]
    elif text.endswith("万"):
        multiplier = 10_000.0
        text = text[:-1]
    elif text.endswith("%"):
        multiplier = 0.01
        text = text[:-1]
    try:
        return float(text) * multiplier
    except ValueError:
        return None


def build_etf_execution_report(
    etf_code: str,
    *,
    avg_daily_turnover_cny: Any = None,
    fund_size_cny: Any = None,
    tracking_error: Any = None,
) -> ETFExecutionReport:
    """Build an :class:`ETFExecutionReport` from known metrics.

    Thresholds:
    - average daily turnover < 50mm CNY and fund size < 100mm CNY => insufficient
    - annualized tracking error > 0.5% => degraded
    """
    limits = _thresholds()
    turnover = _to_float(avg_daily_turnover_cny)
    fund_size = _to_float(fund_size_cny)
    te = _to_float(tracking_error)

    reasons: list[str] = []
    degraded: list[str] = []

    if turnover is None or fund_size is None:
        reasons.append("ETF 执行性数据不足")
        degraded.append("ETF 流动性/规模数据缺失")
        return ETFExecutionReport(
            etf_code=etf_code,
            data_status="insufficient",
            reasons=reasons,
            data_dimensions_degraded=degraded,
            avg_daily_turnover_cny=turnover,
            fund_size_cny=fund_size,
            tracking_error=te,
        )

    low_turnover = turnover < limits["min_avg_daily_turnover_cny"]
    low_size = fund_size < limits["min_fund_size_cny"]
    if low_turnover:
        degraded.append("ETF 流动性 < 5000万")
    if low_size:
        degraded.append("ETF 规模 < 1亿")

    if low_turnover and low_size:
        return ETFExecutionReport(
            etf_code=etf_code,
            data_status="insufficient",
            reasons=["ETF 流动性与规模均低于执行门槛"],
            data_dimensions_degraded=degraded,
            avg_daily_turnover_cny=turnover,
            fund_size_cny=fund_size,
            tracking_error=te,
        )

    if te is not None and te > limits["max_tracking_error"]:
        degraded.append("ETF 跟踪误差 > 0.5%")
        return ETFExecutionReport(
            etf_code=etf_code,
            data_status="degraded",
            reasons=["ETF 跟踪误差高于 0.5%"],
            data_dimensions_degraded=degraded,
            avg_daily_turnover_cny=turnover,
            fund_size_cny=fund_size,
            tracking_error=te,
        )

    if degraded:
        reasons.append("ETF 存在单项执行性弱点但未触发 NEUTRAL")

    return ETFExecutionReport(
        etf_code=etf_code,
        data_status="ok",
        reasons=reasons or ["ETF 执行性通过"],
        data_dimensions_degraded=[],
        avg_daily_turnover_cny=turnover,
        fund_size_cny=fund_size,
        tracking_error=te,
    )


def _records(payload: Any) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        return [payload]
    if hasattr(payload, "to_dict"):
        try:
            rows = payload.to_dict("records")
            return [row for row in rows if isinstance(row, dict)]
        except Exception:
            return []
    return []


def _first_metric(
    rows: list[dict[str, Any]], candidates: tuple[str, ...]
) -> float | None:
    for row in rows:
        for key in candidates:
            if key in row:
                value = _to_float(row.get(key))
                if value is not None:
                    return value
    return None


def _avg_turnover_from_hist(rows: list[dict[str, Any]]) -> float | None:
    values: list[float] = []
    for row in rows[-20:]:
        value = _first_metric(
            [row],
            ("成交额", "成交额(元)", "amount", "turnover", "turnover_cny"),
        )
        if value is not None:
            values.append(value)
    return statistics.fmean(values) if values else None


def _tracking_error_from_hist(rows: list[dict[str, Any]]) -> float | None:
    explicit = _first_metric(rows, ("tracking_error", "跟踪误差", "年化跟踪误差"))
    if explicit is not None:
        return explicit
    diffs: list[float] = []
    for row in rows[-60:]:
        etf_ret = _first_metric([row], ("etf_return", "ETF收益率", "日收益率"))
        index_ret = _first_metric([row], ("index_return", "指数收益率"))
        if etf_ret is not None and index_ret is not None:
            diffs.append(etf_ret - index_ret)
    if len(diffs) < 2:
        return None
    return statistics.stdev(diffs) * math.sqrt(252)


def _fetch_akshare_metrics(etf_code: str) -> dict[str, float | None]:
    """Best-effort akshare adapter; callers should treat failures as missing data."""
    try:
        import akshare as ak  # type: ignore
    except Exception:
        return {
            "avg_daily_turnover_cny": None,
            "fund_size_cny": None,
            "tracking_error": None,
        }

    info_rows: list[dict[str, Any]] = []
    hist_rows: list[dict[str, Any]] = []
    try:
        info_rows = _records(ak.fund_etf_fund_info_em(fund=etf_code))
    except TypeError:
        try:
            info_rows = _records(ak.fund_etf_fund_info_em(symbol=etf_code))
        except Exception:
            info_rows = []
    except Exception:
        info_rows = []

    try:
        hist_rows = _records(
            ak.fund_etf_hist_em(symbol=etf_code, period="daily", adjust="")
        )
    except TypeError:
        try:
            hist_rows = _records(ak.fund_etf_hist_em(symbol=etf_code))
        except Exception:
            hist_rows = []
    except Exception:
        hist_rows = []

    fund_size = _first_metric(
        info_rows,
        ("基金规模", "基金规模(亿元)", "规模", "资产净值", "fund_size_cny"),
    )
    turnover = _avg_turnover_from_hist(hist_rows)
    tracking_error = _tracking_error_from_hist(hist_rows)
    return {
        "avg_daily_turnover_cny": turnover,
        "fund_size_cny": fund_size,
        "tracking_error": tracking_error,
    }


def check_etf_execution(etf_code: str) -> ETFExecutionReport:
    """Fetch ETF execution metrics and return a thresholded report."""
    metrics = _fetch_akshare_metrics(etf_code)
    return build_etf_execution_report(etf_code, **metrics)
