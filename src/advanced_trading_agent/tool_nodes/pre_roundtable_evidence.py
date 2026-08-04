"""Pre-roundtable evidence collection for NEUTRAL priority decisions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


DataStatus = Literal["ok", "degraded", "insufficient"]


@dataclass(frozen=True)
class PreRoundtableEvidenceReport:
    """Evidence status consumed by vote aggregation and System Agent."""

    data_status: DataStatus
    data_dimensions_degraded: list[str] = field(default_factory=list)
    evidence_refs: list[str] = field(default_factory=list)
    neutral_sources: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly audit payload."""
        return {
            "data_status": self.data_status,
            "data_dimensions_degraded": list(self.data_dimensions_degraded),
            "evidence_refs": list(self.evidence_refs),
            "neutral_sources": list(self.neutral_sources),
        }


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if hasattr(value, "model_dump"):
        try:
            payload = value.model_dump(mode="json")
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}
    if hasattr(value, "to_dict"):
        try:
            payload = value.to_dict()
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}
    return {}


def _collect_source(
    state: dict[str, Any],
    source: str,
) -> tuple[str, list[str], list[str]]:
    top_status = state.get(f"{source}_data_status")
    top_degraded = state.get(f"{source}_data_dimensions_degraded")
    report = _as_dict(state.get(f"{source}_report"))
    tier2 = state.get("tier2_data") or {}
    tier2_block = _as_dict(tier2.get(source))

    status = str(
        top_status
        or report.get("data_status")
        or tier2_block.get("data_status")
        or "ok"
    )
    degraded: list[str] = []
    for value in (
        top_degraded,
        report.get("data_dimensions_degraded"),
        tier2_block.get("data_dimensions_degraded"),
    ):
        if isinstance(value, list):
            degraded.extend(str(item) for item in value)

    evidence_refs: list[str] = []
    if state.get(f"{source}_stance") is not None:
        evidence_refs.append(f"state.{source}_stance")
    if report:
        evidence_refs.append(f"state.{source}_report")
    if source in tier2:
        evidence_refs.append(f"tier2_data.{source}")
    return status, degraded, evidence_refs


def collect_pre_roundtable_evidence(
    state: dict[str, Any],
) -> PreRoundtableEvidenceReport:
    """Merge Round 1 evidence status before the voting roundtable."""
    degraded: list[str] = []
    evidence_refs: list[str] = []
    neutral_sources: list[str] = []
    saw_degraded = False

    # 2026-08-05 (M6): 覆盖全部 Round 1 evidence source (M/E/A/B + industry/etf),
    # 不只 industry/etf 两条 — 否则 market/event/analysis/backtest 任一
    # data_status=insufficient 都不会触发 ADR-0011 §规则 18 的 NEUTRAL 强制.
    for source in (
        "market",
        "event",
        "analysis",
        "backtest",
        "industry_quality",
        "etf_microstructure",
    ):
        status, source_degraded, source_refs = _collect_source(state, source)
        degraded.extend(source_degraded)
        evidence_refs.extend(source_refs)
        if status == "insufficient":
            neutral_sources.append(source)
        elif status in {"degraded", "partial"}:
            saw_degraded = True

    if neutral_sources:
        data_status: DataStatus = "insufficient"
    elif saw_degraded or degraded:
        data_status = "degraded"
    else:
        data_status = "ok"

    return PreRoundtableEvidenceReport(
        data_status=data_status,
        data_dimensions_degraded=list(dict.fromkeys(degraded)),
        evidence_refs=list(dict.fromkeys(evidence_refs)),
        neutral_sources=neutral_sources,
    )
