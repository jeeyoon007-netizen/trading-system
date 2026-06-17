"""Filesystem-backed validation registry with atomic history updates."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any


class ValidationRegistry:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.records_dir = self.root / "records"
        self.records_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def register(self, validation: dict[str, Any]) -> Path:
        candidate_id = _safe_id(validation.get("candidate_id"))
        required = {
            "robustness_score",
            "monte_carlo_score",
            "validation_report",
            "timestamp",
        }
        missing = required - set(validation)
        if missing:
            raise ValueError(
                f"validation registry record is missing: {sorted(missing)}"
            )

        path = self.records_dir / f"{candidate_id}.json"
        with self._lock:
            current = _read_json(path) if path.is_file() else {}
            history = list(current.get("validation_reports", []))
            history.append(
                {
                    "timestamp": validation["timestamp"],
                    "monte_carlo_score": float(
                        validation["monte_carlo_score"]
                    ),
                    "pass": bool(validation.get("pass", False)),
                    "recommendation": validation.get("recommendation"),
                    "report_path": str(validation["validation_report"]),
                }
            )
            record = {
                "candidate_id": candidate_id,
                "robustness_score": float(validation["robustness_score"]),
                "monte_carlo_score": float(
                    validation["monte_carlo_score"]
                ),
                "validation_reports": history,
                "timestamp": validation["timestamp"],
                "advisory_only": True,
                "automatic_approval": False,
            }
            _atomic_write_json(path, record)
        return path

    def get(self, candidate_id: str) -> dict[str, Any] | None:
        path = self.records_dir / f"{_safe_id(candidate_id)}.json"
        return _read_json(path) if path.is_file() else None

    def query(
        self,
        *,
        min_robustness_score: float | None = None,
        min_monte_carlo_score: float | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        records = [_read_json(path) for path in self.records_dir.glob("*.json")]
        if min_robustness_score is not None:
            records = [
                item
                for item in records
                if float(item.get("robustness_score", 0.0))
                >= min_robustness_score
            ]
        if min_monte_carlo_score is not None:
            records = [
                item
                for item in records
                if float(item.get("monte_carlo_score", 0.0))
                >= min_monte_carlo_score
            ]
        records.sort(
            key=lambda item: (
                float(item.get("monte_carlo_score", 0.0)),
                float(item.get("robustness_score", 0.0)),
            ),
            reverse=True,
        )
        return records[:limit]


def _safe_id(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("candidate_id must be a non-empty string")
    allowed = (
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "0123456789-_"
    )
    if any(character not in allowed for character in value):
        raise ValueError("candidate_id contains unsupported characters")
    return value


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"invalid validation registry record: {path}")
    return payload


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temporary, path)
