"""Monte Carlo simulation and candidate validation orchestration."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from monte_carlo_score import calculate_monte_carlo_score
from optimization.search_space import SearchSpace
from validation.metrics import (
    backtest_metrics,
    degradation,
    distribution_summary,
    sequence_metrics,
)
from validation.perturbations import (
    DEFAULT_COMMISSION_RATES,
    ENTRY_DELAYS,
    SLIPPAGE_LEVELS,
    config_with_commission,
    config_with_slippage,
    delay_patterns,
)
from validation.validation_report import (
    build_validation_report,
    write_validation_report,
)
from validation_registry import ValidationRegistry


class MonteCarloEngine:
    def __init__(
        self,
        *,
        simulations: int = 1000,
        seed: int | None = None,
    ) -> None:
        if isinstance(simulations, bool) or not 1 <= simulations <= 100_000:
            raise ValueError("simulations must be between 1 and 100000")
        self.simulations = simulations
        self.seed = seed

    def run(
        self,
        trades: Iterable[Any],
        *,
        initial_capital: float,
    ) -> dict[str, Any]:
        if initial_capital <= 0:
            raise ValueError("initial_capital must be positive")
        trade_list = list(trades)
        if not trade_list:
            raise ValueError("Monte Carlo validation requires at least one trade")
        pnls = np.asarray(
            [float(getattr(trade, "pnl", trade)) for trade in trade_list],
            dtype=float,
        )
        if not np.all(np.isfinite(pnls)):
            raise ValueError("trade PnL contains non-finite values")

        rng = np.random.default_rng(self.seed)
        returns: list[float] = []
        drawdowns: list[float] = []
        sharpes: list[float] = []
        for _ in range(self.simulations):
            metrics = sequence_metrics(
                rng.permutation(pnls),
                initial_capital,
            )
            returns.append(metrics["total_return"])
            drawdowns.append(metrics["max_drawdown"])
            sharpes.append(metrics["sharpe"])

        baseline = sequence_metrics(pnls, initial_capital)
        winners = int(np.count_nonzero(pnls > 0))
        return {
            "simulations": self.simulations,
            "trade_count": int(pnls.size),
            "preserved_win_rate": winners / int(pnls.size),
            "baseline": baseline,
            "return_distribution": distribution_summary(returns),
            "drawdown_distribution": distribution_summary(drawdowns),
            "sharpe_distribution": distribution_summary(sharpes),
            "probability_of_loss": float(
                np.count_nonzero(np.asarray(returns) < 0)
                / self.simulations
            ),
        }


class MonteCarloValidator:
    def __init__(
        self,
        *,
        research_root: Path,
        pipeline_module: Any,
        schemas_module: Any,
    ) -> None:
        self.research_root = research_root.resolve()
        self.pipeline = pipeline_module
        self.schemas = schemas_module
        self.artifacts_root = self.research_root / "artifacts"

    def run(
        self,
        *,
        candidate_path: Path,
        simulations: int = 1000,
        commission_rates: Iterable[float] | None = None,
    ) -> dict[str, Any]:
        candidate = self._read_candidate(candidate_path)
        base_config = self.schemas.ResearchConfig.from_file(
            self.research_root / "config.json"
        )
        if base_config.market_analysis.data_mode != "simulation":
            raise PermissionError(
                "Monte Carlo validation requires simulation data mode"
            )
        search_space = SearchSpace.from_config(base_config)
        expected_parameters = set(search_space.definitions)
        actual_parameters = set(candidate["parameters"])
        if actual_parameters != expected_parameters:
            raise ValueError(
                "candidate parameters do not match the configured search "
                f"space: expected={sorted(expected_parameters)}, "
                f"actual={sorted(actual_parameters)}"
            )
        config = search_space.apply(
            base_config,
            candidate["parameters"],
        )
        stock_dfs = self.pipeline.step_1_load_data(config)
        stock_dfs = self.pipeline.step_2_compute_indicators(
            stock_dfs,
            config,
        )
        patterns = self.pipeline.step_3_chart_patterns(stock_dfs, config)
        market = self.pipeline.step_4_market_analysis(stock_dfs, config)
        baseline_result = self.pipeline.run_portfolio_backtest(
            stock_dfs,
            patterns,
            market,
            config,
        )
        if not baseline_result.trades:
            raise RuntimeError(
                "candidate validation backtest produced zero trades"
            )

        seed = _deterministic_seed(
            str(candidate["candidate_id"]),
            simulations,
        )
        monte_carlo = MonteCarloEngine(
            simulations=simulations,
            seed=seed,
        ).run(
            baseline_result.trades,
            initial_capital=float(baseline_result.initial_capital),
        )
        baseline = backtest_metrics(baseline_result)
        slippage = self._slippage_scenarios(
            config=config,
            stock_dfs=stock_dfs,
            patterns=patterns,
            market=market,
            baseline_result=baseline_result,
            baseline=baseline,
        )
        commissions = self._commission_scenarios(
            config=config,
            stock_dfs=stock_dfs,
            patterns=patterns,
            market=market,
            baseline_result=baseline_result,
            baseline=baseline,
            commission_rates=commission_rates,
        )
        delays = self._delay_scenarios(
            config=config,
            stock_dfs=stock_dfs,
            patterns=patterns,
            market=market,
            baseline=baseline,
        )
        score, components = calculate_monte_carlo_score(
            monte_carlo=monte_carlo,
            slippage=slippage,
            entry_delay=delays,
        )
        advisory_pass = (
            score >= 70.0
            and float(baseline["total_return"]) > 0
        )
        recommendation = _recommendation(score, advisory_pass)
        timestamp = datetime.now().astimezone().isoformat()
        degradation_tables = {
            "slippage": slippage,
            "commission": commissions,
            "entry_delay": delays,
        }
        report = build_validation_report(
            candidate=candidate,
            timestamp=timestamp,
            simulations=simulations,
            monte_carlo=monte_carlo,
            degradation_tables=degradation_tables,
            score=score,
            score_components=components,
            advisory_pass=advisory_pass,
            recommendation=recommendation,
        )
        report_path, snapshot_path = write_validation_report(
            report,
            self.artifacts_root
            / "validation"
            / str(candidate["candidate_id"]),
        )
        registry = ValidationRegistry(
            self.artifacts_root / "validation_registry"
        )
        registry.register(
            {
                "candidate_id": candidate["candidate_id"],
                "robustness_score": candidate["robustness_score"],
                "monte_carlo_score": score,
                "validation_report": snapshot_path,
                "timestamp": timestamp,
                "pass": advisory_pass,
                "recommendation": recommendation,
            }
        )
        return {
            "score": score,
            "pass": advisory_pass,
            "summary": {
                "candidate_id": candidate["candidate_id"],
                "simulations": simulations,
                "trade_count": monte_carlo["trade_count"],
                "baseline_return": baseline["total_return"],
                "percentile_returns": monte_carlo[
                    "return_distribution"
                ],
                "percentile_drawdowns": monte_carlo[
                    "drawdown_distribution"
                ],
                "recommendation": recommendation,
                "advisory_only": True,
            },
            "risk_report": {
                "risk_distribution": {
                    "sharpe": monte_carlo["sharpe_distribution"],
                    "probability_of_loss": monte_carlo[
                        "probability_of_loss"
                    ],
                },
                "degradation_tables": degradation_tables,
                "score_components": components,
                "report_path": str(report_path),
                "approval_state_changed": False,
                "automatic_approval": False,
            },
        }

    def _slippage_scenarios(
        self,
        *,
        config: Any,
        stock_dfs: dict[str, Any],
        patterns: dict[str, dict[int, list[Any]]],
        market: dict[int, Any],
        baseline_result: Any,
        baseline: dict[str, float | int],
    ) -> list[dict[str, Any]]:
        scenarios: list[dict[str, Any]] = []
        baseline_rate = float(config.backtest.slippage_bps) / 10_000.0
        for rate in SLIPPAGE_LEVELS:
            result = (
                baseline_result
                if math.isclose(rate, baseline_rate)
                else self.pipeline.run_portfolio_backtest(
                    stock_dfs,
                    patterns,
                    market,
                    config_with_slippage(config, rate),
                )
            )
            metrics = backtest_metrics(result)
            scenarios.append(
                {
                    "slippage_rate": rate,
                    "slippage_percent": rate * 100.0,
                    "metrics": metrics,
                    "degradation": degradation(baseline, metrics),
                }
            )
        return scenarios

    def _commission_scenarios(
        self,
        *,
        config: Any,
        stock_dfs: dict[str, Any],
        patterns: dict[str, dict[int, list[Any]]],
        market: dict[int, Any],
        baseline_result: Any,
        baseline: dict[str, float | int],
        commission_rates: Iterable[float] | None,
    ) -> list[dict[str, Any]]:
        rates = _commission_rates(
            commission_rates,
            float(config.backtest.commission_rate),
        )
        scenarios: list[dict[str, Any]] = []
        baseline_rate = float(config.backtest.commission_rate)
        for rate in rates:
            result = (
                baseline_result
                if math.isclose(rate, baseline_rate)
                else self.pipeline.run_portfolio_backtest(
                    stock_dfs,
                    patterns,
                    market,
                    config_with_commission(config, rate),
                )
            )
            metrics = backtest_metrics(result)
            scenarios.append(
                {
                    "commission_rate": rate,
                    "commission_percent": rate * 100.0,
                    "metrics": metrics,
                    "degradation": degradation(baseline, metrics),
                }
            )
        return scenarios

    def _delay_scenarios(
        self,
        *,
        config: Any,
        stock_dfs: dict[str, Any],
        patterns: dict[str, dict[int, list[Any]]],
        market: dict[int, Any],
        baseline: dict[str, float | int],
    ) -> list[dict[str, Any]]:
        lengths = {
            stock_code: len(frame)
            for stock_code, frame in stock_dfs.items()
        }
        scenarios: list[dict[str, Any]] = []
        for bars in ENTRY_DELAYS:
            delayed_patterns = delay_patterns(patterns, bars, lengths)
            result = self.pipeline.run_portfolio_backtest(
                stock_dfs,
                delayed_patterns,
                market,
                config,
            )
            metrics = backtest_metrics(result)
            scenarios.append(
                {
                    "entry_delay_bars": bars,
                    "metrics": metrics,
                    "degradation": degradation(baseline, metrics),
                }
            )
        return scenarios

    @staticmethod
    def _read_candidate(path: Path) -> dict[str, Any]:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("candidate artifact must contain a JSON object")
        required = {
            "candidate_id",
            "parameters",
            "robustness_score",
            "timestamp",
            "study_name",
        }
        missing = required - set(payload)
        if missing:
            raise ValueError(
                f"candidate artifact is missing: {sorted(missing)}"
            )
        candidate_id = payload["candidate_id"]
        if not isinstance(candidate_id, str) or not candidate_id:
            raise ValueError("candidate_id must be a non-empty string")
        allowed = (
            "abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            "0123456789-_"
        )
        if any(character not in allowed for character in candidate_id):
            raise ValueError("candidate_id contains unsupported characters")
        if not isinstance(payload["parameters"], dict):
            raise ValueError("candidate parameters must be a JSON object")
        score = float(payload["robustness_score"])
        if not math.isfinite(score) or not 0 <= score <= 100:
            raise ValueError("robustness_score must be between 0 and 100")
        return payload


def _commission_rates(
    configured: Iterable[float] | None,
    baseline: float,
) -> tuple[float, ...]:
    raw = (
        list(configured)
        if configured is not None
        else list(DEFAULT_COMMISSION_RATES)
    )
    raw.append(baseline)
    rates: list[float] = []
    for value in raw:
        rate = float(value)
        if not math.isfinite(rate) or not 0 <= rate <= 0.05:
            raise ValueError(
                "commission rates must be finite and between 0 and 0.05"
            )
        rates.append(rate)
    return tuple(sorted(set(rates)))


def _deterministic_seed(candidate_id: str, simulations: int) -> int:
    digest = hashlib.sha256(
        f"{candidate_id}:{simulations}".encode("utf-8")
    ).digest()
    return int.from_bytes(digest[:8], "big")


def _recommendation(score: float, advisory_pass: bool) -> str:
    if advisory_pass and score >= 85:
        return "robust_under_tested_conditions"
    if advisory_pass:
        return "acceptable_for_manual_review"
    if score >= 50:
        return "requires_additional_review"
    return "fragile_or_overfit_risk"
