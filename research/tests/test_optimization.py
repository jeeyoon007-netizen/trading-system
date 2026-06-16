from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import optuna
import pytest

from candidate_registry import CandidateRegistry
from optimization.exports import export_candidates
from optimization.objective import WFOObjective, build_candidate
from optimization.optimizer import OptimizationRunner
from optimization.search_space import SearchSpace
from robustness_score import calculate_robustness_score
from schemas import ResearchConfig


@pytest.fixture
def optimization_tmp_path():
    path = (
        Path(__file__).resolve().parent
        / "_optimization_tmp"
        / str(uuid4())
    )
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _config(**search_space) -> ResearchConfig:
    return ResearchConfig(
        target_stocks=["TEST"],
        market_analysis={
            "sector_map": {"TEST": "test"},
            "kospi_proxy_codes": ["TEST"],
        },
        wfo={
            "in_sample_months": 2,
            "out_of_sample_months": 1,
            "min_trades_per_window": 2,
            "min_oos_windows": 3,
            "parameter_grid": [
                {
                    "stop_loss_atr_multiplier": 2.0,
                    "take_profit_atr_multiplier": 3.0,
                }
            ],
        },
        optimization={"search_space": search_space},
    )


def _summary(
    *,
    sharpe: float = 1.0,
    profit_factor: float = 1.5,
    drawdown: float = 0.1,
    statuses: tuple[str, ...] = ("valid", "valid", "valid"),
):
    windows = [
        SimpleNamespace(
            total_trades=index + 2,
            status=status,
        )
        for index, status in enumerate(statuses)
    ]
    return SimpleNamespace(
        windows=windows,
        valid_windows=sum(status == "valid" for status in statuses),
        avg_sharpe=sharpe,
        avg_profit_factor=profit_factor,
        max_mdd=drawdown,
    )


def test_search_space_supports_all_required_types():
    config = _config(
        **{
            "indicators.mfi_period": {
                "type": "int",
                "low": 10,
                "high": 20,
                "step": 2,
            },
            "backtest.stop_loss_atr_multiplier": {
                "type": "float",
                "low": 1.0,
                "high": 3.0,
                "step": 0.5,
            },
            "wyckoff.trend_consecutive_count": {
                "type": "categorical",
                "choices": [2, 3, 4],
            },
            "backtest.allow_short_selling": {"type": "boolean"},
        }
    )
    space = SearchSpace.from_config(config)
    trial = optuna.trial.FixedTrial(
        {
            "indicators.mfi_period": 12,
            "backtest.stop_loss_atr_multiplier": 1.5,
            "wyckoff.trend_consecutive_count": 4,
            "backtest.allow_short_selling": True,
        }
    )

    values = space.suggest(trial)
    applied = space.apply(config, values)

    assert applied.indicators.mfi_period == 12
    assert applied.backtest.stop_loss_atr_multiplier == 1.5
    assert applied.wyckoff.trend_consecutive_count == 4
    assert applied.backtest.allow_short_selling is True


def test_search_space_rejects_operational_paths():
    config = _config(
        **{
            "market_analysis.data_mode": {
                "type": "categorical",
                "choices": ["simulation", "live"],
            }
        }
    )

    with pytest.raises(ValueError, match="immutable"):
        SearchSpace.from_config(config)


def test_objective_penalizes_failed_windows_and_insufficient_trades():
    strong = build_candidate(
        summary=_summary(),
        parameters={"x": 1},
        min_trades_per_window=2,
        study_name="study",
        trial_number=1,
    )
    weak = build_candidate(
        summary=_summary(statuses=("valid", "insufficient_data", "valid")),
        parameters={"x": 2},
        min_trades_per_window=10,
        study_name="study",
        trial_number=2,
    )

    assert strong["objective_value"] > weak["objective_value"]
    assert strong["robustness_score"] > weak["robustness_score"]
    assert weak["metrics"]["failed_wfo_windows"] == 1


def test_objective_fixes_candidate_parameters_for_wfo():
    config = _config(
        **{
            "backtest.stop_loss_atr_multiplier": {
                "type": "float",
                "low": 1.0,
                "high": 3.0,
                "step": 0.5,
            }
        }
    )
    seen = []

    def evaluator(candidate_config):
        seen.append(candidate_config.wfo.parameter_grid)
        return _summary()

    objective = WFOObjective(
        base_config=config,
        search_space=SearchSpace.from_config(config),
        evaluator=evaluator,
        study_name="study",
    )
    value = objective(
        optuna.trial.FixedTrial(
            {"backtest.stop_loss_atr_multiplier": 2.5}
        )
    )

    assert value > 0
    assert seen == [
        [
            {
                "stop_loss_atr_multiplier": 2.5,
                "take_profit_atr_multiplier": 3.0,
            }
        ]
    ]


def test_robustness_score_is_bounded_and_rewards_stability():
    stable = calculate_robustness_score(
        oos_sharpe=1.0,
        profit_factor=1.5,
        max_drawdown=0.1,
        wfo_pass_rate=1.0,
        trade_counts=[10, 10, 10],
    )
    unstable = calculate_robustness_score(
        oos_sharpe=1.0,
        profit_factor=1.5,
        max_drawdown=0.1,
        wfo_pass_rate=1.0,
        trade_counts=[1, 10, 30],
    )

    assert 0 <= unstable < stable <= 100


def test_export_and_registry_query(optimization_tmp_path):
    tmp_path = optimization_tmp_path
    candidates = [
        {
            "candidate_id": f"study-{index:06d}",
            "study_name": "study",
            "trial_number": index,
            "timestamp": "2026-06-11T00:00:00+09:00",
            "parameters": {"x": index},
            "metrics": {"oos_sharpe": float(index)},
            "objective_value": float(index),
            "robustness_score": float(index),
        }
        for index in range(25)
    ]
    exports = export_candidates(candidates, tmp_path / "candidates")
    registry = CandidateRegistry(tmp_path / "registry")
    registry.register_many(candidates)

    assert len(exports) == 20
    assert exports[0].name == "candidate_001.json"
    assert not (tmp_path / "candidates" / "candidate_021.json").exists()
    assert registry.get("study-000024")["parameters"]["x"] == 24
    assert [
        item["candidate_id"]
        for item in registry.query(study_name="study", limit=2)
    ] == ["study-000024", "study-000023"]


def test_optimizer_persists_study_exports_and_registry(
    optimization_tmp_path,
):
    tmp_path = optimization_tmp_path
    config = _config(
        **{
            "backtest.max_holding_bars": {
                "type": "int",
                "low": 8,
                "high": 12,
                "step": 2,
            }
        }
    )
    (tmp_path / "config.json").write_text(
        json.dumps(config.model_dump(mode="json")),
        encoding="utf-8",
    )

    class FakePipeline:
        @staticmethod
        def step_1_load_data(config):
            return {"TEST": object()}

        @staticmethod
        def step_2_compute_indicators(stock_dfs, config):
            return stock_dfs

        @staticmethod
        def step_3_chart_patterns(stock_dfs, config):
            return {"TEST": {}}

        @staticmethod
        def step_4_market_analysis(stock_dfs, config):
            return {}

        @staticmethod
        def walk_forward_optimization(stock_dfs, patterns, market, config):
            return _summary(
                sharpe=config.backtest.max_holding_bars / 10
            )

    import schemas

    result = OptimizationRunner(
        research_root=tmp_path,
        pipeline_module=FakePipeline,
        schemas_module=schemas,
    ).run(trials=3, study_name="unit_study")

    assert result["best_candidate"]["research_only"] is True
    assert len(result["top_candidates"]) == 3
    assert (tmp_path / "artifacts" / "optuna" / "unit_study.sqlite3").exists()
    assert (
        tmp_path / "artifacts" / "candidates" / "candidate_001.json"
    ).exists()
    assert CandidateRegistry(
        tmp_path / "artifacts" / "candidate_registry"
    ).query(study_name="unit_study")
