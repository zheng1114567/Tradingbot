"""Compatibility data schemas for DataAgent boundaries.

These models describe point-in-time market and event records consumed by the
tests and older callers. Agent decision/report schemas live in
``advanced_trading_agent.agents.schemas``.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class PointInTime(BaseModel):
    """Point-in-time metadata attached to market data."""

    as_of_date: date
    available_at: datetime | None = None
    source: str | None = None


class MarketSchema(BaseModel):
    """Market breadth and index snapshot."""

    pit: PointInTime
    index_close: float
    index_change_pct: float
    advance_count: int = Field(ge=0)
    decline_count: int = Field(ge=0)
    limit_up_count: int = Field(ge=0)
    limit_down_count: int = Field(ge=0)
    total_volume_cny: float = Field(ge=0)


class EventSchema(BaseModel):
    """Structured event evidence record."""

    pit: PointInTime
    event_id: str
    event_type: str
    summary: str
    direction: Literal["利好", "利空", "中性"]
    confidence: float = Field(ge=0, le=1)
    transmission_path: str
    direct_beneficiaries: list[str] = Field(default_factory=list)
    evidence_level: str
    pricing_status: str
    chain_quality: Literal["direct", "indirect", "weak"]
