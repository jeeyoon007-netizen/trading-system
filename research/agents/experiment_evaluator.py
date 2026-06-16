"""후보별 연구 지표를 하나의 비교 점수로 통합한다."""

from __future__ import annotations

import math
from statistics import fmean, pstdev
from typing import Any


SCORE_WEIGHTS = {
    "oos_sharpe": 0.25,
    "profit_factor": 0.15,
    "drawdown": 0.15,
    "wfo_pass_rate": 0.15,
    "monte_carlo": 0.20,
    "stability": 0.10,
}


class ExperimentEvaluator:
    """점수는 순위 산정용이며 승인 판단으로 사용하지 않는다."""

    def evaluate(
        self,
        candidate_records: list[dict[str, Any]],
    ) -> dict[str, Any]:
        scored = [self._score_record(record) for record in candidate_records]
        scored.sort(
            key=lambda item: (
                item["experiment_score"],
                item["components"]["monte_carlo"],
                item["components"]["oos_sharpe"],
            ),
            reverse=True,
        )
        for rank, item in enumerate(scored, start=1):
            item["rank"] = rank

        eligible = [
            item
            for item in scored
            if not item["failure_reasons"]
            and item["monte_carlo_available"]
        ]
        recommended = eligible[0] if eligible else None
        recommendation = (
            {
                "candidate_id": recommended["candidate_id"],
                "experiment_score": recommended["experiment_score"],
                "disposition": "recommended_for_manual_review",
                "advisory_only": True,
                "approved": False,
            }
            if recommended is not None
            else {
                "candidate_id": None,
                "experiment_score": None,
                "disposition": "no_candidate_recommended",
                "advisory_only": True,
                "approved": False,
            }
        )
        return {
            "schema_version": "1.0",
            "weights": SCORE_WEIGHTS,
            "rankings": scored,
            "recommendation": recommendation,
            "approval_state_changed": False,
            "automatic_approval": False,
        }

    def _score_record(
        self,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        candidate = record.get("candidate", {})
        metrics = candidate.get("metrics", {})
        if not isinstance(metrics, dict):
            metrics = {}
        monte_carlo = record.get("monte_carlo")
        mc_available = isinstance(monte_carlo, dict)
        mc_score = (
            _finite(monte_carlo.get("score", 0.0))
            if mc_available
            else 0.0
        )

        sharpe = _finite(metrics.get("oos_sharpe", 0.0))
        profit_factor = max(
            0.0,
            _finite(metrics.get("profit_factor", 0.0)),
        )
        drawdown = max(
            0.0,
            _finite(metrics.get("max_drawdown", 1.0)),
        )
        pass_rate = _clamp(
            _finite(metrics.get("wfo_pass_rate", 0.0))
        )
        trade_counts = metrics.get("trade_counts_by_window", [])

        components = {
            "oos_sharpe": 100.0 * _clamp((sharpe + 1.0) / 3.0),
            "profit_factor": 100.0 * _clamp(profit_factor / 2.0),
            "drawdown": 100.0 * _clamp(1.0 - drawdown / 0.30),
            "wfo_pass_rate": 100.0 * pass_rate,
            "monte_carlo": _bounded(mc_score),
            "stability": _trade_count_stability(trade_counts),
        }
        score = sum(
            components[name] * weight
            for name, weight in SCORE_WEIGHTS.items()
        )
        failure_reasons = _failure_reasons(
            sharpe=sharpe,
            profit_factor=profit_factor,
            drawdown=drawdown,
            pass_rate=pass_rate,
            monte_carlo_score=mc_score,
            monte_carlo_available=mc_available,
            execution_errors=record.get("execution_errors", []),
        )
        return {
            "candidate_id": candidate.get("candidate_id"),
            "parameters": candidate.get("parameters", {}),
            "raw_metrics": {
                "oos_sharpe": sharpe,
                "profit_factor": profit_factor,
                "max_drawdown": drawdown,
                "wfo_pass_rate": pass_rate,
                "monte_carlo_score": mc_score if mc_available else None,
            },
            "components": {
                key: round(value, 6)
                for key, value in components.items()
            },
            "experiment_score": round(_bounded(score), 6),
            "monte_carlo_available": mc_available,
            "comparison": record.get("comparison"),
            "failure_reasons": failure_reasons,
            "research_only": True,
            "approved": False,
        }


def _failure_reasons(
    *,
    sharpe: float,
    profit_factor: float,
    drawdown: float,
    pass_rate: float,
    monte_carlo_score: float,
    monte_carlo_available: bool,
    execution_errors: Any,
) -> list[str]:
    reasons: list[str] = []
    if execution_errors:
        reasons.append("execution_error")
    if not monte_carlo_available:
        reasons.append("monte_carlo_unavailable")
    if sharpe <= 0:
        reasons.append("non_positive_oos_sharpe")
    if profit_factor < 1.0:
        reasons.append("profit_factor_below_one")
    if drawdown >= 0.30:
        reasons.append("drawdown_at_or_above_30_percent")
    if pass_rate < 0.50:
        reasons.append("wfo_pass_rate_below_50_percent")
    if monte_carlo_available and monte_carlo_score < 50.0:
        reasons.append("monte_carlo_score_below_50")
    return reasons


def _trade_count_stability(values: Any) -> float:
    if not isinstance(values, list) or not values:
        return 0.0
    counts = [
        max(0.0, _finite(value))
        for value in values
    ]
    mean = fmean(counts)
    if mean <= 0:
        return 0.0
    if len(counts) == 1:
        return 100.0
    coefficient_of_variation = pstdev(counts) / mean
    return 100.0 * _clamp(1.0 / (1.0 + coefficient_of_variation))


def _finite(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _bounded(value: float) -> float:
    return max(0.0, min(100.0, value))
