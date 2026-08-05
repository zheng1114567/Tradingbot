"""数据访问契约 (Data Access Contract) — 给 vendor_router 的 method 定义
canonical 字段 schema, 在路由返回后校验+归一化。

背景: 免费数据源 (akshare/eastmoney/baostock/CLS 等) 字段漂移是普遍生产问题
(列改名/缺字段后静默产出垃圾)。参考 TradingAgents v0.3 的 Data Access Contract:
- 必填字段缺失 → ``ContractValidationError`` → 路由视为该供应商失败, fall through 下一家。
- 数值字段做宽松 coercion (``float | None``)。
- 未注册 method (get_snapshot / get_st_status / list[str] 类) → 原样透传。
- ``ATA_CONTRACT_VALIDATION=0`` 可逃生关闭。
"""

from __future__ import annotations

import logging
import os
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

logger = logging.getLogger(__name__)


class ContractValidationError(ValueError):
    """契约校验失败: 供应商返回的记录不符合 canonical schema。"""


def validation_enabled() -> bool:
    return os.environ.get("ATA_CONTRACT_VALIDATION", "1") != "0"


# canonical 模型: extra="allow" 保留下游依赖的额外字段, 只对 canonical 字段校验/coerce。
class DailyBarRecord(BaseModel):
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


class NewsRecord(BaseModel):
    model_config = ConfigDict(extra="allow")
    title: str
    summary: str = ""
    source: str = ""
    time: str = ""
    url: str = ""
    type: str = ""
    code: str = ""
    data_source: str = ""


class SectorRecord(BaseModel):
    model_config = ConfigDict(extra="allow")
    sector_name: str
    change_pct: float | None = None
    strength_score: float | None = None
    sector_code: str = ""
    sector_type: str = ""
    net_inflow_main: float | None = None
    data_source: str = ""


class SectorConstituentRecord(BaseModel):
    model_config = ConfigDict(extra="allow")
    code: str
    name: str = ""
    sector: str = ""
    data_source: str = ""


class EtfSpotRecord(BaseModel):
    model_config = ConfigDict(extra="allow")
    code: str
    name: str = ""
    sector: str = ""
    price: float | None = None
    premium_discount: float | None = None
    amount: float | None = None
    data_source: str = ""


class LimitUpStockRecord(BaseModel):
    model_config = ConfigDict(extra="allow")
    code: str
    name: str = ""
    board_count: int | None = None
    reason: str = ""


# method → canonical 模型注册表。未注册的 method 原样透传。
_METHOD_CONTRACT: dict[str, type[BaseModel]] = {
    "get_daily": DailyBarRecord,
    "get_etf_daily": DailyBarRecord,
    "get_news": NewsRecord,
    "get_sector_news": NewsRecord,
    "get_sector": SectorRecord,
    "get_sector_constituents": SectorConstituentRecord,
    "get_etf_spot": EtfSpotRecord,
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
]
