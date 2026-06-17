"""Validated Optuna search spaces backed exclusively by config.json."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from optuna.trial import Trial


IMMUTABLE_PATHS = {
    "target_stocks",
    "timeframe",
    "data_dir",
    "output_dir",
    "market_analysis.data_mode",
    "market_analysis.sector_map",
    "market_analysis.kospi_proxy_codes",
    "backtest.initial_capital",
    "backtest.slippage_bps",
    "backtest.commission_rate",
    "backtest.sell_tax_rate",
    "backtest.annualization_periods",
    "wfo",
    "failure_analysis",
    "sample_data",
    "optimization",
}


@dataclass(frozen=True)
class SearchSpace:
    definitions: dict[str, Any]

    @classmethod
    def from_config(cls, config: Any) -> "SearchSpace":
        optimization = getattr(config, "optimization", None)
        if optimization is None or not optimization.search_space:
            raise ValueError(
                "config.json must define optimization.search_space"
            )
        definitions = dict(optimization.search_space)
        for path in definitions:
            _validate_mutable_path(config, path)
        return cls(definitions=definitions)

    def suggest(self, trial: Trial) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for path, definition in self.definitions.items():
            if definition.type == "int":
                values[path] = trial.suggest_int(
                    path,
                    int(definition.low),
                    int(definition.high),
                    step=int(definition.step or 1),
                    log=definition.log,
                )
            elif definition.type == "float":
                values[path] = trial.suggest_float(
                    path,
                    float(definition.low),
                    float(definition.high),
                    step=(
                        float(definition.step)
                        if definition.step is not None
                        else None
                    ),
                    log=definition.log,
                )
            elif definition.type == "categorical":
                values[path] = trial.suggest_categorical(
                    path,
                    list(definition.choices),
                )
            elif definition.type == "boolean":
                values[path] = trial.suggest_categorical(
                    path,
                    [False, True],
                )
            else:
                raise ValueError(
                    f"unsupported optimization type: {definition.type}"
                )
        return values

    def apply(self, base_config: Any, values: dict[str, Any]) -> Any:
        config = copy.deepcopy(base_config)
        for path, value in values.items():
            if path not in self.definitions:
                raise ValueError(f"parameter is outside search space: {path}")
            _set_path(config, path, value)
        return type(base_config).model_validate(
            config.model_dump(mode="python")
        )


def _validate_mutable_path(config: Any, path: str) -> None:
    if not path or path.startswith("_") or ".." in path:
        raise ValueError(f"invalid optimization path: {path!r}")
    if any(path == item or path.startswith(f"{item}.") for item in IMMUTABLE_PATHS):
        raise ValueError(f"optimization path is immutable: {path}")
    current = config
    parts = path.split(".")
    for part in parts:
        if part.startswith("_") or not hasattr(current, part):
            raise ValueError(f"unknown optimization path: {path}")
        current = getattr(current, part)
    if not isinstance(current, (str, int, float, bool)):
        raise ValueError(f"optimization path must target a scalar: {path}")


def _set_path(config: Any, path: str, value: Any) -> None:
    parts = path.split(".")
    target = config
    for part in parts[:-1]:
        target = getattr(target, part)
    setattr(target, parts[-1], value)
