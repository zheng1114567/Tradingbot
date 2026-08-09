"""数据访问契约 (Data Access Contract) — 给 vendor_router 的 method 定义
canonical 字段 schema, 在路由返回后校验+归一化。

背景: 免费数据源 (akshare/eastmoney/baostock/CLS 等) 字段漂移是普遍生产问题
(列改名/缺字段后静默产出垃圾)。参考 TradingAgents v0.3 的 Data Access Contract:
- 必填字段缺失 → ``ContractValidationError`` → 路由视为该供应商失败, fall through 下一家。
- 数值字段做宽松 coercion (``float | None``)。
- 未注册 method (get_snapshot / get_st_status / list[str] 类) → 原样透传。
- ``ATA_CONTRACT_VALIDATION=0`` 可逃生关闭。

ADR-0030 / ADR-0031: 所有 canonical schema 继承 ``BaseEnvelopeFields``，
新增 envelope_version/source/source_endpoint/is_proxy/proxy_reason/raw_hash 等
字段。``validate_and_normalize`` 不剥这些字段。
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

logger = logging.getLogger(__name__)


class BaseEnvelopeFields(BaseModel):
    """所有 canonical schema 共用的 envelope 字段（ADR-0030 + 0031）。

    默认值与字段语义:
    - is_proxy=False：真实数据；True 表示此记录为 proxy / fallback（见 ADR-0031）。
    - proxy_reason=""：人类可读（如 "dragon_tiger_proxy_for_northbound"）。
    - source=""：provider 名（akshare/eastmoney/...）。
    - source_endpoint=""：URL/socket 标识。
    - ingested_at=None：旧缓存为 None 时由 backfill 补齐（LEGACY 标）。
    - raw_hash=""：payload sha256 摘要；旧缓存为空。
    - envelope_version="v1"：唯一识别 schema 版本（不与 vendor_version 混）。
    """

    is_proxy: bool = False
    proxy_reason: str = ""
    source: str = ""
    source_endpoint: str = ""
    ingested_at: datetime | None = None
    raw_hash: str = ""
    envelope_version: Literal["v1"] = "v1"
    vendor_version: str | None = None
    quality_flags: list[str] = []


class ContractValidationError(ValueError):
    """契约校验失败: 供应商返回的记录不符合 canonical schema。"""


def validation_enabled() -> bool:
    return os.environ.get("ATA_CONTRACT_VALIDATION", "1") != "0"


# canonical 模型: extra="allow" 保留下游依赖的额外字段, 只对 canonical 字段校验/coerce。
class DailyBarRecord(BaseEnvelopeFields):
    model_config = ConfigDict(extra="allow")
    trade_date: str
    code: str = ""
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    volume: float | None = None
    amount: float | None = None
    amplitude: float | None = None
    pct_chg: float | None = None
    change: float | None = None
    turnover_rate: float | None = None
    pre_close: float | None = None
    data_source: str = ""


class NewsRecord(BaseEnvelopeFields):
    model_config = ConfigDict(extra="allow")
    title: str
    summary: str = ""
    source: str = ""
    time: str = ""
    url: str = ""
    type: str = ""
    code: str = ""
    data_source: str = ""


class SectorRecord(BaseEnvelopeFields):
    model_config = ConfigDict(extra="allow")
    sector_name: str
    change_pct: float | None = None
    strength_score: float | None = None
    sector_code: str = ""
    sector_type: str = ""
    net_inflow_main: float | None = None
    data_source: str = ""


class SectorConstituentRecord(BaseEnvelopeFields):
    model_config = ConfigDict(extra="allow")
    code: str
    name: str = ""
    sector: str = ""
    data_source: str = ""


class EtfSpotRecord(BaseEnvelopeFields):
    model_config = ConfigDict(extra="allow")
    code: str
    name: str = ""
    sector: str = ""
    price: float | None = None
    premium_discount: float | None = None
    amount: float | None = None
    data_source: str = ""


class LimitUpStockRecord(BaseEnvelopeFields):
    model_config = ConfigDict(extra="allow")
    code: str
    name: str = ""
    board_count: int | None = None
    reason: str = ""


# ADR-0031 / 0030: 新增 3 个 canonical schema 覆盖资金流 / 风险状态 / 估值。
# 字段命名/单位在 docstring 固定，避免不同 vendor 漂移。
class CapitalFlowRecord(BaseEnvelopeFields):
    """资金流（个股/板块）。

    单位：元（净额）。所有 net_* 字段允许 None（口径不可得）。
    window: 数据窗口（"1d" / "5d" / "20d"）。
    """

    model_config = ConfigDict(extra="allow")
    code: str
    trade_date: str
    net_main: float | None = None  # 主力（大单+特大单）
    net_huge: float | None = None  # 特大单
    net_big: float | None = None  # 大单
    net_medium: float | None = None  # 中单
    net_small: float | None = None  # 小单
    window: str = "1d"


class RiskStatusRecord(BaseEnvelopeFields):
    """风险名单 / 涨跌停 / 停牌 / 退市。

    kind ∈ {st, suspended, delisting, limit_up, limit_down}。
    """

    model_config = ConfigDict(extra="allow")
    kind: Literal["st", "suspended", "delisting", "limit_up", "limit_down"]
    code: str
    as_of_date: str
    reason: str = ""
    restore_date: str | None = None
    name: str = ""


class ValuationRecord(BaseEnvelopeFields):
    """估值（个股/板块）。

    PE/PB/PS 均为 ttm 时点值；None 表示口径不可得。
    """

    model_config = ConfigDict(extra="allow")
    code: str
    trade_date: str
    pe_ttm: float | None = None
    pb: float | None = None
    ps_ttm: float | None = None
    pe_percentile: float | None = None  # 历史分位 0-100
    pb_percentile: float | None = None


# method → canonical 模型注册表。未注册的 method 原样透传。
_METHOD_CONTRACT: dict[str, type[BaseModel]] = {
    "get_daily": DailyBarRecord,
    "get_etf_daily": DailyBarRecord,
    "get_news": NewsRecord,
    "get_sector_news": NewsRecord,
    "get_sector": SectorRecord,
    "get_sector_constituents": SectorConstituentRecord,
    "get_etf_spot": EtfSpotRecord,
    "get_capital_flow": CapitalFlowRecord,
    "get_risk_status": RiskStatusRecord,
    "get_valuation": ValuationRecord,
}

# 供应商异形键 → canonical 键 (仅 canonical 缺失时应用)。方向: {canonical: old}。
_METHOD_ALIASES: dict[str, dict[str, str]] = {
    "get_daily": {
        "trade_date": "date",
        "pct_chg": "pctChg",
        "turnover_rate": "turn",
        "pre_close": "preclose",
    },
    "get_etf_daily": {"trade_date": "date"},
}


def _apply_aliases(record: dict[str, Any], aliases: dict[str, str]) -> dict[str, Any]:
    if not aliases:
        return record
    out = dict(record)
    for canonical, old in aliases.items():
        if canonical not in out and old in out:
            out[canonical] = out[old]
    return out


def validate_and_normalize(method: str, vendor: str, result: Any) -> Any:
    """在 ``route_to_vendor`` 返回值上做契约校验+归一化。

    - 逃生开关 / 未注册 method → 原样透传。
    - 空 list → 透传 (走原 ``is_empty`` → no_data 路径)。
    - list 记录 → 逐条校验; 缺必填/非 dict → ``ContractValidationError``。
    - dict 结果 (get_limit_up_tiers) → 校验内部 ``stocks`` 列表 (宽松)。
    """
    if not validation_enabled():
        return result
    model_cls = _METHOD_CONTRACT.get(method)
    if model_cls is None:
        return result
    aliases = _METHOD_ALIASES.get(method, {})

    if isinstance(result, list):
        if not result:
            return result
        out: list[Any] = []
        for item in result:
            if not isinstance(item, dict):
                raise ContractValidationError(
                    f"{method}/{vendor}: 记录不是 dict ({type(item).__name__})"
                )
            out.append(_validate_record(method, vendor, model_cls, item, aliases))
        return out

    if isinstance(result, dict):
        # dict 型方法: 只对内部股票列表做宽松校验, 外层结构透传
        stocks = result.get("stocks")
        if method == "get_limit_up_tiers" and isinstance(stocks, list) and stocks:
            result = dict(result)
            result["stocks"] = [
                _validate_record(method, vendor, LimitUpStockRecord, item, {})
                if isinstance(item, dict)
                else item
                for item in stocks
            ]
        return result

    return result


def _validate_record(
    method: str,
    vendor: str,
    model_cls: type[BaseModel],
    item: dict[str, Any],
    aliases: dict[str, str],
) -> dict[str, Any]:
    mapped = _apply_aliases(item, aliases)
    try:
        return model_cls.model_validate(mapped).model_dump()
    except ValidationError as exc:
        raise ContractValidationError(
            f"{method}/{vendor} schema 不符: {exc.errors()[0].get('loc', '?')} "
            f"{exc.errors()[0].get('msg', '')}"
        ) from exc


__all__ = [
    "validate_and_normalize",
    "ContractValidationError",
    "validation_enabled",
    "BaseEnvelopeFields",
    "DailyBarRecord",
    "NewsRecord",
    "SectorRecord",
    "SectorConstituentRecord",
    "EtfSpotRecord",
    "LimitUpStockRecord",
    "CapitalFlowRecord",
    "RiskStatusRecord",
    "ValuationRecord",
]
