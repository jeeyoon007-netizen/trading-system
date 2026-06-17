"""Metrics shared by Monte Carlo and execution stress tests."""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np


PERCENTILES = (5, 25, 50, 75, 95)


def sequence_metrics(
    pnls: Iterable[float],
    initial_capital: float,
    *,
    annualization_periods: int = 252,
) -> dict[str, float]:
    values = [float(value) for value in pnls]
    equity = float(initial_capital)
    peak = equity
    max_drawdown = 0.0
    returns: list[float] = []
    for pnl in values:
        previous = equity
        equity += pnl
        if previous > 0:
            returns.append(pnl / previous)
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - equity) / peak)

    sharpe = 0.0
    if len(returns) >= 2:
        mean_return = float(np.mean(returns))
        std_return = float(np.std(returns, ddof=1))
        if std_return > 0:
            sharpe = (
                mean_return
                / std_return
                * math.sqrt(float(annualization_periods))
            )
    total_return = (
        (equity - initial_capital) / initial_capital
        if initial_capital > 0
        else 0.0
    )
    return {
        "total_return": finite(total_return),
        "max_drawdown": finite(max_drawdown),
        "sharpe": finite(sharpe),
        "final_equity": finite(equity),
    }


def backtest_metrics(result: Any) -> dict[str, float | int]:
    trades = list(result.trades)
    winners = sum(float(trade.pnl) > 0 for trade in trades)
    total_return = (
        (float(result.final_capital) - float(result.initial_capital))
        / float(result.initial_capital)
        if float(result.initial_capital) > 0
        else 0.0
    )
    return {
        "trades": len(trades),
        "win_rate": winners / len(trades) if trades else 0.0,
        "total_return": finite(total_return),
        "max_drawdown": finite(float(result.max_drawdown)),
        "sharpe": finite(float(result.sharpe_ratio)),
        "final_capital": finite(float(result.final_capital)),
    }


def percentile_table(values: Iterable[float]) -> dict[str, float]:
    array = np.asarray(list(values), dtype=float)
    if array.size == 0:
        return {f"p{percentile}": 0.0 for percentile in PERCENTILES}
    results = np.percentile(array, PERCENTILES)
    return {
        f"p{percentile}": finite(float(value))
        for percentile, value in zip(PERCENTILES, results)
    }


def distribution_summary(values: Iterable[float]) -> dict[str, float]:
    array = np.asarray(list(values), dtype=float)
    if array.size == 0:
        return {
            "mean": 0.0,
            "std": 0.0,
            **percentile_table([]),
        }
    return {
        "mean": finite(float(np.mean(array))),
        "std": finite(float(np.std(array))),
        **percentile_table(array),
    }


def degradation(
    baseline: dict[str, float | int],
    stressed: dict[str, float | int],
) -> dict[str, float]:
    baseline_return = float(baseline["total_return"])
    stressed_return = float(stressed["total_return"])
    return_delta = baseline_return - stressed_return
    return {
        "return_delta": finite(return_delta),
        "relative_return_degradation": finite(
            return_delta / max(abs(baseline_return), 0.01)
        ),
        "drawdown_delta": finite(
            float(stressed["max_drawdown"])
            - float(baseline["max_drawdown"])
        ),
        "sharpe_delta": finite(
            float(stressed["sharpe"]) - float(baseline["sharpe"])
        ),
        "trade_count_delta": float(
            int(stressed["trades"]) - int(baseline["trades"])
        ),
    }


def finite(value: float) -> float:
    return float(value) if math.isfinite(value) else 0.0
