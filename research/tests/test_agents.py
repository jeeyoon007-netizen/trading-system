from __future__ import annotations

import json
import shutil
from pathlib import Path
from uuid import uuid4

import pytest

from agents.experiment_evaluator import ExperimentEvaluator
from agents.research_agent import ResearchAgent


@pytest.fixture
def agent_tmp_path():
    path = (
        Path(__file__).resolve().parent
        / "_agent_tmp"
        / str(uuid4())
    )
    path.mkdir(parents=True)
    config = {
        "optimization": {
            "search_space": {
                "indicators.mfi_period": {
                    "type": "int",
                    "low": 10,
                    "high": 20,
                    "step": 2,
                },
                "indicators.adx_trend_threshold": {
                    "type": "float",
                    "low": 20,
                    "high": 35,
                    "step": 5,
                },
            }
        }
    }
    (path / "config.json").write_text(
        json.dumps(config),
        encoding="utf-8",
    )
    strategy_dir = path / "outputs" / "runs" / "current"
    strategy_dir.mkdir(parents=True)
    (strategy_dir / "strategy.json").write_text(
        "{}",
        encoding="utf-8",
    )
    (path / "outputs" / "current.json").write_text(
        json.dumps({"run_path": "runs/current"}),
        encoding="utf-8",
    )
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _candidate(
    candidate_id: str,
    *,
    sharpe: float,
    profit_factor: float,
    drawdown: float,
    pass_rate: float,
    strategy_path: str | None = None,
):
    candidate = {
        "candidate_id": candidate_id,
        "parameters": {"indicators.mfi_period": 14},
        "metrics": {
            "oos_sharpe": sharpe,
            "profit_factor": profit_factor,
            "max_drawdown": drawdown,
            "wfo_pass_rate": pass_rate,
            "trade_counts_by_window": [10, 11, 9],
        },
        "robustness_score": 80.0,
    }
    if strategy_path is not None:
        candidate["strategy_path"] = strategy_path
    return candidate


class FakeToolClient:
    def __init__(self):
        self.calls = []
        self.candidates = [
            _candidate(
                "study-000001",
                sharpe=1.4,
                profit_factor=1.6,
                drawdown=0.08,
                pass_rate=0.9,
                strategy_path="artifacts/strategies/candidate.json",
            ),
            _candidate(
                "study-000002",
                sharpe=-0.2,
                profit_factor=0.8,
                drawdown=0.35,
                pass_rate=0.4,
            ),
        ]

    def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "get_project_state":
            return {
                "current_version": "0.1.0",
                "current_phase": "research",
                "approval_status": "blocked",
                "approved": False,
                "recent_execution_metrics": {},
            }
        if name == "run_optuna":
            return {
                "best_candidate": self.candidates[0],
                "top_candidates": self.candidates,
                "study_summary": {
                    "requested_trials": arguments["trials"],
                    "exported_files": [
                        "artifacts/candidates/candidate_001.json",
                        "artifacts/candidates/candidate_002.json",
                    ],
                },
            }
        if name == "run_montecarlo":
            score = (
                88.0
                if arguments["candidate_path"].endswith("001.json")
                else 40.0
            )
            return {
                "score": score,
                "pass": score >= 70,
                "summary": {"candidate_id": "candidate"},
                "risk_report": {
                    "automatic_approval": False,
                    "approval_state_changed": False,
                },
            }
        if name == "compare_strategy":
            return {
                "status": "success",
                "metric_deltas_b_minus_a": {"sharpe": 0.2},
                "leaders": {"sharpe": "strategy_b"},
            }
        raise AssertionError(f"unexpected tool: {name}")


def test_research_agent_runs_tools_and_writes_auditable_artifacts(
    agent_tmp_path,
):
    client = FakeToolClient()

    result = ResearchAgent(
        research_root=agent_tmp_path,
        tool_client=client,
    ).run(
        objective="Improve robustness of ADX+MFI strategy",
        budget=9,
    )

    report_path = Path(result["report_path"])
    experiment_dir = report_path.parent
    plan = json.loads(
        (experiment_dir / "experiment_plan.json").read_text(
            encoding="utf-8"
        )
    )
    score = json.loads(
        (experiment_dir / "experiment_score.json").read_text(
            encoding="utf-8"
        )
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    actions = [
        json.loads(line)
        for line in (experiment_dir / "actions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]

    assert plan["optimization"]["budget"] == 9
    assert plan["validation"]["baseline_strategy_path"] == (
        "outputs/runs/current/strategy.json"
    )
    assert list(plan["parameter_search"]["search_space"]) == [
        "indicators.mfi_period",
        "indicators.adx_trend_threshold",
    ]
    assert score["rankings"][0]["candidate_id"] == "study-000001"
    assert result["recommendation"]["approved"] is False
    assert report["automatic_approval"] is False
    assert report["orders_placed"] is False
    assert report["rejected_candidates"][0]["candidate_id"] == (
        "study-000002"
    )
    assert any(
        action["action"] == "compare_strategy"
        and action["status"] == "success"
        for action in actions
    )
    assert any(
        action["action"] == "compare_strategy"
        and action["status"] == "skipped"
        for action in actions
    )
    assert {name for name, _ in client.calls} <= {
        "get_project_state",
        "run_optuna",
        "run_montecarlo",
        "compare_strategy",
    }


def test_evaluator_penalizes_missing_validation_and_weak_metrics():
    strong = {
        "candidate": _candidate(
            "strong",
            sharpe=1.0,
            profit_factor=1.5,
            drawdown=0.1,
            pass_rate=0.8,
        ),
        "monte_carlo": {"score": 80.0},
        "comparison": None,
        "execution_errors": [],
    }
    weak = {
        "candidate": _candidate(
            "weak",
            sharpe=-1.0,
            profit_factor=0.5,
            drawdown=0.4,
            pass_rate=0.2,
        ),
        "monte_carlo": None,
        "comparison": None,
        "execution_errors": [{"stage": "run_montecarlo"}],
    }

    result = ExperimentEvaluator().evaluate([weak, strong])

    assert result["rankings"][0]["candidate_id"] == "strong"
    assert result["rankings"][0]["experiment_score"] > (
        result["rankings"][1]["experiment_score"]
    )
    assert "monte_carlo_unavailable" in (
        result["rankings"][1]["failure_reasons"]
    )
    assert result["automatic_approval"] is False
