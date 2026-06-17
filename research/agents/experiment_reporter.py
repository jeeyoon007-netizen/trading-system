"""실험 계획, 로그, 점수, 보고서를 원자적으로 저장한다."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any


class ExperimentReporter:
    def __init__(self, research_root: Path, experiment_id: str) -> None:
        self.research_root = research_root.resolve()
        self.experiment_dir = (
            self.research_root
            / "artifacts"
            / "experiments"
            / _safe_id(experiment_id)
        )
        self.experiment_dir.mkdir(parents=True, exist_ok=False)
        self._log_lock = threading.Lock()

    @property
    def plan_path(self) -> Path:
        return self.experiment_dir / "experiment_plan.json"

    @property
    def score_path(self) -> Path:
        return self.experiment_dir / "experiment_score.json"

    @property
    def report_path(self) -> Path:
        return self.experiment_dir / "experiment_report.json"

    @property
    def log_path(self) -> Path:
        return self.experiment_dir / "actions.jsonl"

    def write_plan(self, plan: dict[str, Any]) -> Path:
        _atomic_write_json(self.plan_path, plan)
        return self.plan_path

    def write_score(self, score: dict[str, Any]) -> Path:
        _atomic_write_json(self.score_path, score)
        return self.score_path

    def write_report(self, report: dict[str, Any]) -> Path:
        _atomic_write_json(self.report_path, report)
        return self.report_path

    def log_action(
        self,
        *,
        action: str,
        status: str,
        details: dict[str, Any],
        candidate_id: str | None = None,
    ) -> None:
        record = {
            "timestamp": datetime.now().astimezone().isoformat(),
            "action": action,
            "status": status,
            "candidate_id": candidate_id,
            "details": details,
        }
        line = json.dumps(
            record,
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )
        with self._log_lock:
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())


def build_report(
    *,
    plan: dict[str, Any],
    execution: dict[str, Any],
    evaluation: dict[str, Any],
    status: str,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rankings = evaluation.get("rankings", [])
    recommendation = evaluation.get("recommendation", {})
    recommended_id = recommendation.get("candidate_id")
    rejected = [
        {
            "candidate_id": item.get("candidate_id"),
            "failure_reasons": (
                item.get("failure_reasons", [])
                or ["lower_unified_score"]
            ),
            "experiment_score": item.get("experiment_score"),
        }
        for item in rankings
        if item.get("candidate_id") != recommended_id
    ]
    return {
        "schema_version": "1.0",
        "experiment_id": plan["experiment_id"],
        "objective": plan["objective"],
        "status": status,
        "completed_at": datetime.now().astimezone().isoformat(),
        "tested_candidates": execution.get("candidates", []),
        "rankings": rankings,
        "rejected_candidates": rejected,
        "failure_reasons": execution.get("errors", []),
        "recommended_candidate": recommendation,
        "project_state_at_start": execution.get("project_state", {}),
        "optimization_summary": execution.get("optimization", {}).get(
            "study_summary",
            {},
        ),
        "error": error,
        "research_only": True,
        "recommendation_only": True,
        "automatic_approval": False,
        "approval_state_changed": False,
        "deployment_triggered": False,
        "orders_placed": False,
    }


def _safe_id(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("experiment_id must be a non-empty string")
    allowed = (
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "0123456789-_"
    )
    if any(character not in allowed for character in value):
        raise ValueError("experiment_id contains unsupported characters")
    return value


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(
            payload,
            indent=2,
            ensure_ascii=False,
            default=str,
        ),
        encoding="utf-8",
    )
    os.replace(temporary, path)
