"""Production Optuna runner over the existing Research Layer engines."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import optuna
from optuna.samplers import TPESampler
from optuna.storages import RDBStorage
from optuna.trial import TrialState

from candidate_registry import CandidateRegistry
from optimization.exports import export_candidates
from optimization.objective import WFOObjective
from optimization.search_space import SearchSpace


STUDY_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class OptimizationRunner:
    def __init__(
        self,
        *,
        research_root: Path,
        pipeline_module: ModuleType,
        schemas_module: ModuleType,
    ) -> None:
        self.research_root = research_root.resolve()
        self.pipeline = pipeline_module
        self.schemas = schemas_module
        self.artifacts_root = self.research_root / "artifacts"

    def run(
        self,
        *,
        trials: int,
        study_name: str,
        base_config: Any | None = None,
    ) -> dict[str, Any]:
        _validate_request(trials, study_name)
        if base_config is None:
            config_path = self.research_root / "config.json"
            base_config = self.schemas.ResearchConfig.from_file(config_path)
        if base_config.market_analysis.data_mode != "simulation":
            raise PermissionError(
                "optimization requires market_analysis.data_mode=simulation"
            )
        search_space = SearchSpace.from_config(base_config)
        raw_stock_dfs = self.pipeline.step_1_load_data(base_config)

        def evaluate(config: Any) -> Any:
            stock_dfs = self.pipeline.step_2_compute_indicators(
                raw_stock_dfs,
                config,
            )
            patterns = self.pipeline.step_3_chart_patterns(stock_dfs, config)
            market = self.pipeline.step_4_market_analysis(stock_dfs, config)
            return self.pipeline.walk_forward_optimization(
                stock_dfs,
                patterns,
                market,
                config,
            )

        study_dir = self.artifacts_root / "optuna"
        study_dir.mkdir(parents=True, exist_ok=True)
        storage_path = study_dir / f"{study_name}.sqlite3"
        seed = int.from_bytes(
            hashlib.sha256(study_name.encode("utf-8")).digest()[:4],
            "big",
        )
        storage = RDBStorage(
            url=f"sqlite:///{storage_path.as_posix()}"
        )
        try:
            study = optuna.create_study(
                study_name=study_name,
                storage=storage,
                direction="maximize",
                sampler=TPESampler(seed=seed),
                load_if_exists=True,
            )
            study.optimize(
                WFOObjective(
                    base_config=base_config,
                    search_space=search_space,
                    evaluator=evaluate,
                    study_name=study_name,
                ),
                n_trials=trials,
                gc_after_trial=True,
                catch=(RuntimeError, ValueError, ArithmeticError),
            )

            candidates = [
                trial.user_attrs["candidate"]
                for trial in study.trials
                if trial.state == TrialState.COMPLETE
                and isinstance(trial.user_attrs.get("candidate"), dict)
            ]
            candidates.sort(
                key=lambda candidate: (
                    float(candidate["robustness_score"]),
                    float(candidate["objective_value"]),
                ),
                reverse=True,
            )
            top_candidates = candidates[:20]
            if not top_candidates:
                raise RuntimeError(
                    "Optuna study produced no completed candidates"
                )

            exported = export_candidates(
                top_candidates,
                self.artifacts_root / "candidates",
            )
            registry = CandidateRegistry(
                self.artifacts_root / "candidate_registry"
            )
            registry.register_many(candidates)

            states = [trial.state for trial in study.trials]
            summary = {
                "study_name": study_name,
                "requested_trials": trials,
                "total_trials": len(states),
                "completed_trials": states.count(TrialState.COMPLETE),
                "pruned_trials": states.count(TrialState.PRUNED),
                "failed_trials": states.count(TrialState.FAIL),
                "best_objective_value": study.best_value,
                "candidate_count": len(top_candidates),
                "registered_candidates": len(candidates),
                "storage_path": str(storage_path),
                "exported_files": [str(path) for path in exported],
                "approval_state_changed": False,
            }
            return {
                "best_candidate": top_candidates[0],
                "top_candidates": top_candidates,
                "study_summary": summary,
            }
        finally:
            storage.remove_session()
            storage.engine.dispose()


def _validate_request(trials: int, study_name: str) -> None:
    if isinstance(trials, bool) or not 1 <= trials <= 10_000:
        raise ValueError("trials must be between 1 and 10000")
    if not STUDY_NAME_PATTERN.fullmatch(study_name):
        raise ValueError(
            "study_name must be 1-128 ASCII letters, digits, dots, "
            "underscores, or hyphens"
        )
