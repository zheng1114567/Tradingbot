"""DataEnvelope[T] — 数据记录 PIT/Provenance 单一事实源（ADR-0030）。

每个数据 record 经过 ``DataEnvelope.from_record`` 包装后强制携带:

- as_of_date: 数据所属交易日
- event_time: 事件实际发生时间（公告/盘后采集等的精确时间）
- available_at: 系统最早可用时间（盘后/盘中等）
- ingested_at: 进入本系统的时间
- source / source_endpoint / upstream_family: 数据源三层标识
- schema_version / vendor_version: schema 与供应商版本
- raw_hash: payload sha256（缓存去重 + 复盘锚点）
- quality_flags / is_proxy / proxy_reason: ADR-0031 旁证约束
- request_id / trace_id: 与 web request_id 关联

``EnvelopeBatch`` 聚合一批 ``DataEnvelope``，并提供 ``proxy_count`` 与
``independent_upstream_count``，供 ``/api/v1/data/health`` 暴露。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from typing import Any, Generic, Iterable, TypeVar

T = TypeVar("T")

ENVELOPE_VERSION = "v1"
LEGACY_ENVELOPE_VERSION = "legacy"


def _coerce_date(v: Any) -> date:
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, str):
        return date.fromisoformat(v[:10])
    raise ValueError(f"invalid date: {v!r}")


def _coerce_dt(v: Any, field: str) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, str):
        return datetime.fromisoformat(v)
    raise ValueError(f"invalid datetime for {field}: {v!r}")


def _stable_payload_bytes(payload: Any) -> bytes:
    try:
        return json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    except TypeError:
        return repr(payload).encode("utf-8")


def _compute_raw_hash(payload: Any) -> str:
    return hashlib.sha256(_stable_payload_bytes(payload)).hexdigest()


@dataclass
class DataEnvelope(Generic[T]):
    """单条数据的 PIT + provenance 元数据容器。"""

    payload: T
    as_of_date: date
    event_time: datetime | None
    available_at: datetime | None
    ingested_at: datetime
    source: str
    source_endpoint: str
    upstream_family: str
    schema_version: str
    vendor_version: str | None
    raw_hash: str
    quality_flags: set[str] = field(default_factory=set)
    is_proxy: bool = False
    proxy_reason: str = ""
    request_id: str = ""
    trace_id: str = ""
    envelope_version: str = ENVELOPE_VERSION

    @classmethod
    def from_record(
        cls,
        payload: T,
        *,
        method: str,
        source: str,
        source_endpoint: str,
        upstream_family: str,
        as_of_date: Any,
        available_at: Any = None,
        event_time: Any = None,
        run_time: datetime | None = None,
        ingested_at: datetime | None = None,
        vendor_version: str | None = None,
        quality_flags: Iterable[str] | None = None,
        is_proxy: bool = False,
        proxy_reason: str = "",
        request_id: str = "",
        trace_id: str = "",
    ) -> "DataEnvelope[T]":
        ingested = ingested_at or datetime.now()
        raw_hash = _compute_raw_hash(payload)
        return cls(
            payload=payload,
            as_of_date=_coerce_date(as_of_date),
            event_time=_coerce_dt(event_time, "event_time"),
            available_at=_coerce_dt(available_at, "available_at"),
            ingested_at=ingested,
            source=source,
            source_endpoint=source_endpoint,
            upstream_family=upstream_family,
            schema_version=method,
            vendor_version=vendor_version,
            raw_hash=raw_hash,
            quality_flags=set(quality_flags or ()),
            is_proxy=is_proxy,
            proxy_reason=proxy_reason,
            request_id=request_id,
            trace_id=trace_id,
        )

    def is_available_at(self, run_time: datetime) -> bool:
        """PIT 校验：available_at > run_time → 不可用（与 core/point_in_time 一致）。

        当 ``available_at`` / ``run_time`` 时区不同时（offset-aware vs naive），统一剥
        为 naive 比较；不会跨日漂移（应用层应传同一时区）。
        """
        if self.available_at is None:
            return True
        a, r = self.available_at, run_time
        if a.tzinfo is None and r.tzinfo is not None:
            a = a.replace(tzinfo=r.tzinfo)
        elif a.tzinfo is not None and r.tzinfo is None:
            r = r.replace(tzinfo=a.tzinfo)
        return a <= r

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["as_of_date"] = self.as_of_date.isoformat()
        d["event_time"] = self.event_time.isoformat() if self.event_time else None
        d["available_at"] = self.available_at.isoformat() if self.available_at else None
        d["ingested_at"] = self.ingested_at.isoformat()
        d["quality_flags"] = sorted(self.quality_flags)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "DataEnvelope[Any]":
        d = dict(d)
        d["as_of_date"] = _coerce_date(d.get("as_of_date"))
        d["event_time"] = _coerce_dt(d.get("event_time"), "event_time")
        d["available_at"] = _coerce_dt(d.get("available_at"), "available_at")
        d["ingested_at"] = _coerce_dt(d["ingested_at"], "ingested_at")
        d["quality_flags"] = set(d.get("quality_flags") or [])
        d.setdefault("envelope_version", ENVELOPE_VERSION)
        d.setdefault("is_proxy", False)
        d.setdefault("proxy_reason", "")
        d.setdefault("request_id", "")
        d.setdefault("trace_id", "")
        d.setdefault("vendor_version", None)
        return cls(**d)


@dataclass
class EnvelopeBatch:
    """一批 DataEnvelope 聚合，提供 health 端点需要的统计。"""

    method: str
    as_of_date: date
    envelopes: list[DataEnvelope[Any]] = field(default_factory=list)

    @property
    def proxy_count(self) -> int:
        return sum(1 for e in self.envelopes if e.is_proxy)

    @property
    def legacy_unknown_count(self) -> int:
        return sum(
            1 for e in self.envelopes
            if e.envelope_version == LEGACY_ENVELOPE_VERSION
            or (e.envelope_version == ENVELOPE_VERSION and e.raw_hash == "")
        )

    @property
    def independent_upstream_count(self) -> int:
        return len({e.upstream_family for e in self.envelopes if not e.is_proxy})

    @property
    def last_ingested_at(self) -> datetime | None:
        if not self.envelopes:
            return None
        return max(e.ingested_at for e in self.envelopes)


__all__ = [
    "ENVELOPE_VERSION",
    "LEGACY_ENVELOPE_VERSION",
    "DataEnvelope",
    "EnvelopeBatch",
]