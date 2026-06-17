"""Advisory 0-100 Monte Carlo robustness scoring."""

from __future__ import annotations

from typing import Any


def calculate_monte_carlo_score(
    *,
    monte_carlo: dict[str, Any],
    slippage: list[dict[str, Any]],
    entry_delay: list[dict[str, Any]],
) -> tuple[float, dict[str, float]]:
    baseline = monte_carlo["baseline"]
    baseline_return = float(baseline["total_return"])
    return_p5 = float(monte_carlo["return_distribution"]["p5"])
    probability_of_loss = float(monte_carlo["probability_of_loss"])

    if baseline_return <= 0:
        return_stability = 0.0
    else:
        return_stability = (
            100.0
            * _clamp(return_p5 / baseline_return)
            * (1.0 - probability_of_loss)
        )

    baseline_drawdown = float(baseline["max_drawdown"])
    drawdown_p95 = float(monte_carlo["drawdown_distribution"]["p95"])
    if drawdown_p95 <= 0:
        drawdown_stability = 100.0
    else:
        drawdown_stability = 100.0 * _clamp(
            baseline_drawdown / drawdown_p95
        )

    slippage_tolerance = _stress_tolerance(slippage, baseline_return)
    delay_tolerance = _stress_tolerance(entry_delay, baseline_return)

    sharpe = monte_carlo["sharpe_distribution"]
    median_sharpe = float(sharpe["p50"])
    sharpe_iqr = max(0.0, float(sharpe["p75"]) - float(sharpe["p25"]))
    sharpe_level = _clamp((median_sharpe + 2.0) / 4.0) * 100.0
    sharpe_consistency = 100.0 / (1.0 + sharpe_iqr)
    risk_consistency = (
        0.6 * sharpe_level
        + 0.4 * sharpe_consistency
    ) * (1.0 - probability_of_loss)

    components = {
        "return_stability": round(_bounded(return_stability), 6),
        "drawdown_stability": round(_bounded(drawdown_stability), 6),
        "slippage_tolerance": round(_bounded(slippage_tolerance), 6),
        "delay_tolerance": round(_bounded(delay_tolerance), 6),
        "risk_consistency": round(_bounded(risk_consistency), 6),
    }
    score = sum(components.values()) / len(components)
    return round(_bounded(score), 6), components


def _stress_tolerance(
    scenarios: list[dict[str, Any]],
    baseline_return: float,
) -> float:
    if not scenarios:
        return 0.0
    worst_degradation = max(
        0.0,
        max(
            float(item["degradation"]["return_delta"])
            for item in scenarios
        ),
    )
    scale = max(abs(baseline_return), 0.05)
    return 100.0 * _clamp(1.0 - worst_degradation / scale)


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _bounded(value: float) -> float:
    return max(0.0, min(100.0, value))
