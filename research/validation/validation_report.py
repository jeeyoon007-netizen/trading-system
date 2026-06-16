"""Validation report construction and atomic persistence."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def build_validation_report(
    *,
    candidate: dict[str, Any],
    timestamp: str,
    simulations: int,
    monte_carlo: dict[str, Any],
    degradation_tables: dict[str, Any],
    score: float,
    score_components: dict[str, float],
    advisory_pass: bool,
    recommendation: str,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "candidate_id": candidate["candidate_id"],
        "study_name": candidate.get("study_name"),
        "timestamp": timestamp,
        "simulations": simulations,
        "robustness_score": float(candidate["robustness_score"]),
        "monte_carlo_score": score,
        "pass": advisory_pass,
        "percentile_returns": monte_carlo["return_distribution"],
        "percentile_drawdowns": monte_carlo["drawdown_distribution"],
        "risk_distribution": {
            "sharpe": monte_carlo["sharpe_distribution"],
            "probability_of_loss": monte_carlo["probability_of_loss"],
            "baseline": monte_carlo["baseline"],
        },
        "degradation_tables": degradation_tables,
        "score_components": score_components,
        "recommendation": recommendation,
        "advisory_only": True,
        "automatic_approval": False,
        "approval_state_changed": False,
    }


def write_validation_report(
    report: dict[str, Any],
    output_dir: Path,
) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "validation_report.json"
    _atomic_write_json(path, report)
    timestamp = str(report["timestamp"])
    safe_timestamp = "".join(
        character if character.isalnum() or character in "-_." else "-"
        for character in timestamp
    )
    snapshot = output_dir / "reports" / f"{safe_timestamp}.json"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(snapshot, report)
    return path, snapshot


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temporary, path)
