"""연구 목표를 실행 가능한 실험 계획으로 변환한다."""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any


OBJECTIVE_MAX_LENGTH = 500
STUDY_SLUG_PATTERN = re.compile(r"[^a-z0-9]+")


class ExperimentPlanner:
    """Research Layer 설정을 단일 진실 공급원으로 사용하는 계획기."""

    def __init__(self, research_root: Path) -> None:
        self.research_root = research_root.resolve()
        self.config_path = self.research_root / "config.json"

    def create_plan(
        self,
        *,
        experiment_id: str,
        objective: str,
        budget: int,
    ) -> dict[str, Any]:
        objective = _validate_objective(objective)
        budget = _validate_budget(budget)
        config = self._read_config()
        optimization = config.get("optimization")
        if not isinstance(optimization, dict):
            raise ValueError(
                "config.json must define optimization.search_space"
            )
        search_space = optimization.get("search_space")
        if not isinstance(search_space, dict) or not search_space:
            raise ValueError(
                "config.json must define optimization.search_space"
            )
        baseline_strategy_path = self._current_strategy_path(config)

        candidate_limit = min(10, max(3, math.ceil(math.sqrt(budget))))
        study_name = _study_name(objective, experiment_id)
        return {
            "schema_version": "1.0",
            "experiment_id": experiment_id,
            "created_at": datetime.now().astimezone().isoformat(),
            "objective": objective,
            "research_only": True,
            "approval_authority": False,
            "parameter_search": {
                "source": str(self.config_path),
                "search_space": search_space,
            },
            "optimization": {
                "tool": "run_optuna",
                "budget": budget,
                "study_name": study_name,
                "top_candidates_to_validate": candidate_limit,
            },
            "validation": {
                "monte_carlo_tool": "run_montecarlo",
                "simulations_per_candidate": 1000,
                "comparison_tool": "compare_strategy",
                "baseline_strategy_path": baseline_strategy_path,
                "comparison_policy": (
                    "후보와 기준 전략에 strategy_path가 있을 때만 비교"
                ),
            },
            "validation_sequence": [
                "get_project_state",
                "run_optuna",
                "select_top_candidates",
                "run_montecarlo",
                "compare_strategy_when_compatible",
                "calculate_experiment_score",
                "generate_experiment_report",
            ],
            "prohibited_actions": [
                "strategy_approval",
                "deployment",
                "live_trading_change",
                "order_placement",
                "wfo_logic_change",
            ],
        }

    def _read_config(self) -> dict[str, Any]:
        if not self.config_path.is_file():
            raise FileNotFoundError(
                f"Research Layer config not found: {self.config_path}"
            )
        payload = json.loads(self.config_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("config.json must contain a JSON object")
        return payload

    def _current_strategy_path(
        self,
        config: dict[str, Any],
    ) -> str | None:
        output_dir = config.get("output_dir", "outputs")
        if not isinstance(output_dir, str) or not output_dir:
            return None
        output_root = (self.research_root / output_dir).resolve()
        try:
            output_root.relative_to(self.research_root)
        except ValueError:
            return None
        current_path = output_root / "current.json"
        if not current_path.is_file():
            return None
        current = json.loads(current_path.read_text(encoding="utf-8"))
        if not isinstance(current, dict):
            return None
        run_path = current.get("run_path")
        if not isinstance(run_path, str) or not run_path:
            return None
        strategy_path = (output_root / run_path / "strategy.json").resolve()
        try:
            relative = strategy_path.relative_to(self.research_root)
        except ValueError:
            return None
        if not strategy_path.is_file():
            return None
        return relative.as_posix()


def _validate_objective(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("objective must be a string")
    normalized = " ".join(value.split())
    if not normalized:
        raise ValueError("objective must not be empty")
    if len(normalized) > OBJECTIVE_MAX_LENGTH:
        raise ValueError(
            f"objective must be at most {OBJECTIVE_MAX_LENGTH} characters"
        )
    return normalized


def _validate_budget(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("budget must be an integer")
    if not 1 <= value <= 10_000:
        raise ValueError("budget must be between 1 and 10000")
    return value


def _study_name(objective: str, experiment_id: str) -> str:
    slug = STUDY_SLUG_PATTERN.sub(
        "-",
        objective.lower(),
    ).strip("-")
    if not slug:
        slug = "research"
    suffix = experiment_id.replace("-", "")[:12]
    return f"{slug[:80]}-{suffix}"[:128]
