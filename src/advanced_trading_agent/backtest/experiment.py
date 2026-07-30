"""Persistent experiment registry for profit-evaluation runs."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from ..core.atomic_write import atomic_write_jsonl


@dataclass(frozen=True)
class ExperimentRecord:
    """One registered evaluation experiment."""

    run_id: str
    name: str
    created_at: str
    inputs: dict[str, Any]
    metrics: dict[str, Any]
    notes: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ExperimentRegistry:
    """JSONL-backed experiment registry."""

    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def register(
        self,
        *,
        name: str,
        signals: pd.DataFrame | list[dict[str, Any]],
        prices: pd.DataFrame | list[dict[str, Any]],
        metrics: dict[str, Any],
        notes: list[str] | None = None,
    ) -> ExperimentRecord:
        signals_df = pd.DataFrame(signals)
        prices_df = pd.DataFrame(prices)
        inputs = {
            "signals_count": int(len(signals_df)),
            "prices_count": int(len(prices_df)),
            "signals_fingerprint": _fingerprint(signals_df),
            "prices_fingerprint": _fingerprint(prices_df),
        }
        payload = {
            "name": name,
            "inputs": inputs,
            "metrics": metrics,
            "notes": notes or [],
        }
        record = ExperimentRecord(
            run_id=f"exp-{_stable_hash(payload)}",
            name=name,
            created_at=datetime.now().isoformat(),
            inputs=inputs,
            metrics=dict(metrics),
            notes=list(notes or []),
        )
        rows = [item.to_dict() for item in self.load()]
        rows.append(record.to_dict())
        atomic_write_jsonl(self.path, rows)
        return record

    def load(self) -> list[ExperimentRecord]:
        if not self.path.exists():
            return []
        records: list[ExperimentRecord] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            data = json.loads(line)
            records.append(ExperimentRecord(**data))
        return records


def _fingerprint(frame: pd.DataFrame) -> str:
    if frame.empty:
        return "empty"
    normalized = frame.sort_index(axis=1).to_json(orient="records", force_ascii=False, date_format="iso")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _stable_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
