"""Alpha-source attribution helpers for evaluated trades."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd


@dataclass(frozen=True)
class AlphaAttribution:
    """PnL and sample summary for one alpha source."""

    alpha_source: str
    total_pnl: float
    sample_size: int
    avg_return: float


class AlphaAttributionAnalyzer:
    """Split trade PnL across slash-delimited alpha sources."""

    def summarize(self, trades: pd.DataFrame | list[dict[str, Any]]) -> list[AlphaAttribution]:
        frame = pd.DataFrame(trades)
        if frame.empty or "alpha_source" not in frame.columns:
            return []

        buckets: dict[str, dict[str, Any]] = {}
        for _, row in frame.iterrows():
            sources = _split_sources(row.get("alpha_source"))
            if not sources:
                continue
            pnl = float(row.get("pnl", 0.0) or 0.0)
            ret = float(row.get("return", 0.0) or 0.0)
            pnl_share = pnl / len(sources)
            for source in sources:
                bucket = buckets.setdefault(source, {"pnl": 0.0, "returns": []})
                bucket["pnl"] += pnl_share
                bucket["returns"].append(ret)

        return [
            AlphaAttribution(
                alpha_source=source,
                total_pnl=float(values["pnl"]),
                sample_size=len(values["returns"]),
                avg_return=float(sum(values["returns"]) / len(values["returns"])) if values["returns"] else 0.0,
            )
            for source, values in sorted(buckets.items())
        ]


def _split_sources(value: Any) -> list[str]:
    if isinstance(value, list):
        raw = value
    else:
        raw = str(value or "").replace(",", "/").split("/")
    return [str(item).strip() for item in raw if str(item).strip()]
