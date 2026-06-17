"""Candidate robustness scoring for WFO research results."""

from __future__ import annotations

import math
from statistics import fmean, pstdev
from typing import Sequence


def calculate_robustness_score(
    *,
    oos_sharpe: float,
    profit_factor: float,
    max_drawdown: float,
    wfo_pass_rate: float,
    trade_counts: Sequence[int],
) -> float:
    """Return a bounded 0-100 ranking score, never an approval decision."""
    sharpe_score = _clamp((oos_sharpe + 1.0) / 3.0)
    profit_factor_score = _clamp(profit_factor / 2.0)
    drawdown_score = _clamp(1.0 - max_drawdown / 0.30)
    pass_rate_score = _clamp(wfo_pass_rate)
    stability_score = _trade_count_stability(trade_counts)

    score = 100.0 * (
        0.30 * sharpe_score
        + 0.20 * profit_factor_score
        + 0.20 * drawdown_score
        + 0.20 * pass_rate_score
        + 0.10 * stability_score
    )
    return round(_finite(score), 6)


def _trade_count_stability(trade_counts: Sequence[int]) -> float:
    if not trade_counts:
        return 0.0
    values = [max(0, int(value)) for value in trade_counts]
    mean = fmean(values)
    if mean <= 0:
        return 0.0
    if len(values) == 1:
        return 1.0
    coefficient_of_variation = pstdev(values) / mean
    return _clamp(1.0 / (1.0 + coefficient_of_variation))


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, _finite(value)))


def _finite(value: float) -> float:
    return float(value) if math.isfinite(value) else 0.0
