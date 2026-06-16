"""Filesystem-backed candidate registry with atomic records."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Iterable


class CandidateRegistry:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.records_dir = self.root / "records"
        self.records_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def register(self, candidate: dict[str, Any]) -> Path:
        candidate_id = _safe_id(candidate.get("candidate_id"))
        required = {
            "parameters",
            "metrics",
            "robustness_score",
            "timestamp",
            "study_name",
        }
        missing = required - set(candidate)
        if missing:
            raise ValueError(
                f"candidate registry record is missing: {sorted(missing)}"
            )
        path = self.records_dir / f"{candidate_id}.json"
        with self._lock:
            _atomic_write_json(path, candidate)
        return path

    def register_many(
        self,
        candidates: Iterable[dict[str, Any]],
    ) -> list[Path]:
        return [self.register(candidate) for candidate in candidates]

    def get(self, candidate_id: str) -> dict[str, Any] | None:
        path = self.records_dir / f"{_safe_id(candidate_id)}.json"
        if not path.is_file():
            return None
        return _read_json(path)

    def query(
        self,
        *,
        study_name: str | None = None,
        min_robustness_score: float | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        records = [_read_json(path) for path in self.records_dir.glob("*.json")]
        if study_name is not None:
            records = [
                record
                for record in records
                if record.get("study_name") == study_name
            ]
        if min_robustness_score is not None:
            records = [
                record
                for record in records
                if float(record.get("robustness_score", 0.0))
                >= min_robustness_score
            ]
        records.sort(
            key=lambda record: (
                float(record.get("robustness_score", 0.0)),
                float(record.get("objective_value", 0.0)),
            ),
            reverse=True,
        )
        return records[:limit]


def _safe_id(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("candidate_id must be a non-empty string")
    if any(
        character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
        for character in value
    ):
        raise ValueError("candidate_id contains unsupported characters")
    return value


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"invalid registry record: {path}")
    return payload


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temporary, path)
