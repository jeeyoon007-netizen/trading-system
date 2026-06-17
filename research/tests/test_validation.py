from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from monte_carlo_score import calculate_monte_carlo_score
from schemas import ResearchConfig
from validation.metrics import sequence_metrics
from validation.montecarlo import MonteCarloEngine, MonteCarloValidator
from validation.perturbations import delay_patterns
from validation_registry import ValidationRegistry


@pytest.fixture
def validation_tmp_path():
    path = (
        Path(__file__).resolve().parent
        / "_validation_tmp"
        / str(uuid4())
    )
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _trade(pnl: float):
    return SimpleNamespace(pnl=pnl)


def test_trade_sequence_randomization_preserves_payoff_distribution():
    trades = [_trade(100), _trade(-50), _trade(75), _trade(-25)]

    result = MonteCarloEngine(simulations=200, seed=7).run(
        trades,
        initial_capital=10_000,
    )

    assert result["trade_count"] == 4
    assert result["preserved_win_rate"] == pytest.approx(0.5)
    assert result["return_distribution"]["p5"] == pytest.approx(0.01)
    assert (
        result["drawdown_distribution"]["p95"]
        >= result["drawdown_distribution"]["p5"]
    )


def test_delay_patterns_shifts_without_mutating_source():
    patterns = {"TEST": {0: ["a"], 3: ["b"]}}

    shifted = delay_patterns(patterns, 2, {"TEST": 5})

    assert shifted == {"TEST": {2: ["a"]}}
    assert patterns == {"TEST": {0: ["a"], 3: ["b"]}}


def test_validation_registry_keeps_history_and_queries(
    validation_tmp_path,
):
    registry = ValidationRegistry(validation_tmp_path / "registry")
    base = {
        "candidate_id": "study-000001",
        "robustness_score": 80,
        "validation_report": validation_tmp_path / "report.json",
        "recommendation": "manual_review",
    }
    registry.register(
        {
            **base,
            "monte_carlo_score": 60,
            "timestamp": "2026-06-11T01:00:00+09:00",
            "pass": False,
        }
    )
    registry.register(
        {
            **base,
            "monte_carlo_score": 75,
            "timestamp": "2026-06-11T02:00:00+09:00",
            "pass": True,
        }
    )

    record = registry.get("study-000001")
    assert record is not None
    assert record["monte_carlo_score"] == 75
    assert len(record["validation_reports"]) == 2
    assert registry.query(min_monte_carlo_score=70)[0][
        "candidate_id"
    ] == "study-000001"


def test_monte_carlo_score_rewards_stable_positive_results():
    stable = {
        "baseline": {"total_return": 0.20, "max_drawdown": 0.05},
        "return_distribution": {"p5": 0.20},
        "drawdown_distribution": {"p95": 0.06},
        "sharpe_distribution": {
            "p25": 1.1,
            "p50": 1.2,
            "p75": 1.3,
        },
        "probability_of_loss": 0.0,
    }
    fragile = {
        "baseline": {"total_return": -0.05, "max_drawdown": 0.20},
        "return_distribution": {"p5": -0.05},
        "drawdown_distribution": {"p95": 0.35},
        "sharpe_distribution": {
            "p25": -2.0,
            "p50": -1.5,
            "p75": -0.5,
        },
        "probability_of_loss": 1.0,
    }
    mild_stress = [
        {"degradation": {"return_delta": 0.01}},
    ]
    severe_stress = [
        {"degradation": {"return_delta": 0.20}},
    ]

    stable_score, stable_components = calculate_monte_carlo_score(
        monte_carlo=stable,
        slippage=mild_stress,
        entry_delay=mild_stress,
    )
    fragile_score, _ = calculate_monte_carlo_score(
        monte_carlo=fragile,
        slippage=severe_stress,
        entry_delay=severe_stress,
    )

    assert stable_score > fragile_score
    assert set(stable_components) == {
        "return_stability",
        "drawdown_stability",
        "slippage_tolerance",
        "delay_tolerance",
        "risk_consistency",
    }


class FakePipeline:
    @staticmethod
    def step_1_load_data(config):
        return {"TEST": [object()] * 10}

    @staticmethod
    def step_2_compute_indicators(stock_dfs, config):
        return stock_dfs

    @staticmethod
    def step_3_chart_patterns(stock_dfs, config):
        return {"TEST": {0: [object()]}}

    @staticmethod
    def step_4_market_analysis(stock_dfs, config):
        return {}

    @staticmethod
    def run_portfolio_backtest(stock_dfs, patterns, market, config):
        first_pattern = min(patterns.get("TEST", {0: []}), default=0)
        delay_penalty = first_pattern * 100.0
        slippage = config.backtest.slippage_bps / 10_000.0
        commission = config.backtest.commission_rate
        cost_penalty = (
            max(0.0, slippage - 0.001)
            + max(0.0, commission - 0.00015)
        ) * 20_000.0
        pnls = [
            value - delay_penalty - cost_penalty
            for value in (500.0, -100.0, 400.0, -50.0)
        ]
        metrics = sequence_metrics(pnls, 10_000)
        return SimpleNamespace(
            trades=[_trade(value) for value in pnls],
            initial_capital=10_000.0,
            final_capital=metrics["final_equity"],
            max_drawdown=metrics["max_drawdown"],
            sharpe_ratio=metrics["sharpe"],
        )


def test_validator_writes_advisory_report_and_registry(
    validation_tmp_path,
):
    config = ResearchConfig(
        target_stocks=["TEST"],
        market_analysis={
            "sector_map": {"TEST": "test"},
            "kospi_proxy_codes": ["TEST"],
        },
        optimization={
            "search_space": {
                "backtest.max_holding_bars": {
                    "type": "int",
                    "low": 8,
                    "high": 12,
                    "step": 2,
                }
            }
        },
        wfo={
            "in_sample_months": 2,
            "out_of_sample_months": 1,
            "min_trades_per_window": 1,
            "min_oos_windows": 3,
            "parameter_grid": [
                {
                    "stop_loss_atr_multiplier": 2.0,
                    "take_profit_atr_multiplier": 3.0,
                }
            ],
        },
    )
    (validation_tmp_path / "config.json").write_text(
        json.dumps(config.model_dump(mode="json")),
        encoding="utf-8",
    )
    candidate_path = validation_tmp_path / "candidate.json"
    candidate_path.write_text(
        json.dumps(
            {
                "candidate_id": "study-000001",
                "study_name": "study",
                "timestamp": "2026-06-11T00:00:00+09:00",
                "parameters": {"backtest.max_holding_bars": 10},
                "robustness_score": 82.0,
            }
        ),
        encoding="utf-8",
    )

    import schemas

    output = MonteCarloValidator(
        research_root=validation_tmp_path,
        pipeline_module=FakePipeline,
        schemas_module=schemas,
    ).run(
        candidate_path=candidate_path,
        simulations=100,
        commission_rates=[0.001],
    )

    report_path = Path(output["risk_report"]["report_path"])
    report = json.loads(report_path.read_text(encoding="utf-8"))
    registry = ValidationRegistry(
        validation_tmp_path / "artifacts" / "validation_registry"
    )

    assert 0 <= output["score"] <= 100
    assert output["summary"]["advisory_only"] is True
    assert output["risk_report"]["automatic_approval"] is False
    assert report["approval_state_changed"] is False
    assert len(report["degradation_tables"]["slippage"]) == 4
    assert [
        item["commission_rate"]
        for item in report["degradation_tables"]["commission"]
    ] == [0.00015, 0.001]
    assert [item["entry_delay_bars"] for item in report[
        "degradation_tables"
    ]["entry_delay"]] == [1, 2]
    assert registry.get("study-000001")["validation_reports"]
