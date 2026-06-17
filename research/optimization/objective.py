"""Optuna objective built from existing Research Layer WFO results."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Callable

import optuna

from robustness_score import calculate_robustness_score

from optimization.search_space import SearchSpace


class WFOObjective:
    def __init__(
        self,
        *,
        base_config: Any,
        search_space: SearchSpace,
        evaluator: Callable[[Any], Any],
        study_name: str,
    ) -> None:
        self.base_config = base_config
        self.search_space = search_space
        self.evaluator = evaluator
        self.study_name = study_name

    def __call__(self, trial: optuna.Trial) -> float:
        parameters = self.search_space.suggest(trial)
        try:
            config = self.search_space.apply(self.base_config, parameters)
        except ValueError as exc:
            raise optuna.TrialPruned(str(exc)) from exc

        config.wfo.parameter_grid = [
            {
                "stop_loss_atr_multiplier": (
                    config.backtest.stop_loss_atr_multiplier
                ),
                "take_profit_atr_multiplier": (
                    config.backtest.take_profit_atr_multiplier
                ),
            }
        ]
        summary = self.evaluator(config)
        candidate = build_candidate(
            summary=summary,
            parameters=parameters,
            min_trades_per_window=config.wfo.min_trades_per_window,
            study_name=self.study_name,
            trial_number=trial.number,
        )
        trial.set_user_attr("candidate", candidate)
        return float(candidate["objective_value"])


def build_candidate(
    *,
    summary: Any,
    parameters: dict[str, Any],
    min_trades_per_window: int,
    study_name: str,
    trial_number: int,
) -> dict[str, Any]:
    windows = list(summary.windows)
    valid_windows = int(summary.valid_windows)
    total_windows = len(windows)
    failed_windows = max(0, total_windows - valid_windows)
    trade_counts = [int(window.total_trades) for window in windows]
    insufficient_windows = sum(
        window.status != "valid" for window in windows
    )
    pass_rate = (
        valid_windows / total_windows if total_windows else 0.0
    )
    required_trades = min_trades_per_window * total_windows
    actual_trades = sum(trade_counts)
    trade_shortfall = (
        max(0.0, 1.0 - actual_trades / required_trades)
        if required_trades
        else 1.0
    )
    failed_rate = (
        failed_windows / total_windows if total_windows else 1.0
    )
    sharpe = _finite(summary.avg_sharpe)
    profit_factor = max(0.0, _finite(summary.avg_profit_factor))
    max_drawdown = max(0.0, _finite(summary.max_mdd))
    objective_value = (
        sharpe
        + 0.25 * math.log1p(min(profit_factor, 10.0))
        - 2.0 * max_drawdown
        - 1.5 * trade_shortfall
        - 1.5 * failed_rate
    )
    robustness_score = calculate_robustness_score(
        oos_sharpe=sharpe,
        profit_factor=profit_factor,
        max_drawdown=max_drawdown,
        wfo_pass_rate=pass_rate,
        trade_counts=trade_counts,
    )
    return {
        "candidate_id": f"{_slug(study_name)}-{trial_number:06d}",
        "study_name": study_name,
        "trial_number": trial_number,
        "timestamp": datetime.now().astimezone().isoformat(),
        "parameters": parameters,
        "metrics": {
            "oos_sharpe": sharpe,
            "profit_factor": profit_factor,
            "max_drawdown": max_drawdown,
            "wfo_windows": total_windows,
            "valid_wfo_windows": valid_windows,
            "failed_wfo_windows": failed_windows,
            "insufficient_trade_windows": insufficient_windows,
            "wfo_pass_rate": pass_rate,
            "total_oos_trades": actual_trades,
            "trade_counts_by_window": trade_counts,
        },
        "objective_value": round(_finite(objective_value), 12),
        "robustness_score": robustness_score,
        "research_only": True,
        "approval_status": "not_assessed",
    }


def _slug(value: str) -> str:
    return "".join(
        character.lower()
        if character.isalnum() or character in {"-", "_"}
        else "-"
        for character in value
    ).strip("-") or "study"


def _finite(value: float) -> float:
    return float(value) if math.isfinite(value) else 0.0
