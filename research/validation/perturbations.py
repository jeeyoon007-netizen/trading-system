"""Non-destructive execution and timing perturbations."""

from __future__ import annotations

import copy
from typing import Any


SLIPPAGE_LEVELS = (0.0005, 0.0010, 0.0025, 0.0050)
DEFAULT_COMMISSION_RATES = (0.00015, 0.0005, 0.0010, 0.0025, 0.0050)
ENTRY_DELAYS = (1, 2)


def config_with_slippage(config: Any, slippage_rate: float) -> Any:
    if slippage_rate < 0:
        raise ValueError("slippage_rate must be non-negative")
    stressed = copy.deepcopy(config)
    stressed.backtest.slippage_bps = slippage_rate * 10_000.0
    return type(config).model_validate(stressed.model_dump(mode="python"))


def config_with_commission(config: Any, commission_rate: float) -> Any:
    if commission_rate < 0:
        raise ValueError("commission_rate must be non-negative")
    stressed = copy.deepcopy(config)
    stressed.backtest.commission_rate = commission_rate
    return type(config).model_validate(stressed.model_dump(mode="python"))


def delay_patterns(
    patterns_by_stock: dict[str, dict[int, list[Any]]],
    delay_bars: int,
    stock_lengths: dict[str, int],
) -> dict[str, dict[int, list[Any]]]:
    if delay_bars < 0:
        raise ValueError("delay_bars must be non-negative")
    shifted: dict[str, dict[int, list[Any]]] = {}
    for stock_code, by_index in patterns_by_stock.items():
        max_length = stock_lengths.get(stock_code, 0)
        delayed: dict[int, list[Any]] = {}
        for index, patterns in by_index.items():
            target = int(index) + delay_bars
            if target < max_length:
                delayed.setdefault(target, []).extend(list(patterns))
        shifted[stock_code] = delayed
    return shifted
