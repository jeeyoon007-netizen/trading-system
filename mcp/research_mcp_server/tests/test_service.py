from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from research_mcp_server.service import ResearchService


def trade(pnl: float):
    return SimpleNamespace(pnl=pnl)


def backtest_result(*pnls: float, sharpe: float = 1.5, mdd: float = 0.1):
    return SimpleNamespace(
        trades=[trade(value) for value in pnls],
        sharpe_ratio=sharpe,
        max_drawdown=mdd,
    )


def wfo_result(windows: int, valid: int, research_gate_passed: bool):
    return SimpleNamespace(
        windows=[object()] * windows,
        valid_windows=valid,
        research_gate_passed=research_gate_passed,
    )


class FakePaths:
    def resolve_json(self, value: str, *, label: str) -> Path:
        return Path(value).resolve()


class FakeAdapter:
    def __init__(self):
        self.paths = FakePaths()
        self.results = {
            "a.json": (
                backtest_result(10, -5, sharpe=1.0, mdd=0.2),
                wfo_result(4, 3, True),
            ),
            "b.json": (
                backtest_result(12, 8, -4, sharpe=2.0, mdd=0.1),
                wfo_result(5, 4, True),
            ),
        }

    def prepare_strategy(self, path):
        return path

    def run_backtest(self, prepared):
        return self.results[prepared][0]

    def run_wfo(self, prepared):
        return self.results[prepared][1]

    def run_optuna(self, *, trials, study_name):
        candidate = {
            "candidate_id": f"{study_name}-000001",
            "parameters": {"backtest.max_holding_bars": 12},
            "metrics": {"oos_sharpe": 1.2},
            "robustness_score": 75.0,
            "timestamp": "2026-06-11T00:00:00+09:00",
            "study_name": study_name,
        }
        return {
            "best_candidate": candidate,
            "top_candidates": [candidate],
            "study_summary": {
                "study_name": study_name,
                "requested_trials": trials,
            },
        }

    def run_montecarlo(self, *, candidate_path, simulations):
        return {
            "score": 87.0,
            "pass": True,
            "summary": {
                "candidate_id": "study-000001",
                "simulations": simulations,
            },
            "risk_report": {
                "approval_state_changed": False,
                "automatic_approval": False,
            },
        }

    def read_project_state(self):
        return {
            "current_version": "0.2.0",
            "current_phase": "Phase 1",
            "research_gate_status": "failed",
            "research_gate_passed": False,
            "recent_execution_metrics": {"trades": 236},
            "latest_run_id": "run-1",
            "latest_run_status": "success",
        }


def test_backtest_summary_contract():
    service = ResearchService(FakeAdapter())

    result = service.run_backtest("a.json")

    assert result.status == "success"
    assert result.trades == 2
    assert result.win_rate == pytest.approx(0.5)
    assert result.profit_factor == pytest.approx(2.0)
    assert result.sharpe == 1.0
    assert result.max_drawdown == 0.2


def test_compare_strategy_returns_deltas_and_leaders():
    service = ResearchService(FakeAdapter())

    report = service.compare_strategy("a.json", "b.json")

    assert report.metric_deltas_b_minus_a["sharpe"] == 1.0
    assert report.leaders["sharpe"] == "strategy_b"
    assert report.leaders["max_drawdown"] == "strategy_b"
    assert report.strategy_b.wfo.valid_windows == 4


def test_get_project_state_is_structured():
    state = ResearchService(FakeAdapter()).get_project_state()

    assert state.current_version == "0.2.0"
    assert state.research_gate_status == "failed"
    assert state.research_gate_passed is False
    assert state.recent_execution_metrics["trades"] == 236


def test_run_optuna_returns_structured_contract():
    result = ResearchService(FakeAdapter()).run_optuna(
        trials=10,
        study_name="adx_mfi_v1",
    )

    assert result.best_candidate["robustness_score"] == 75.0
    assert result.study_summary["requested_trials"] == 10


def test_run_montecarlo_returns_advisory_contract():
    result = ResearchService(FakeAdapter()).run_montecarlo(
        candidate_path="candidate.json",
        simulations=1000,
    )

    assert result.score == 87.0
    assert result.passed is True
    assert result.model_dump(by_alias=True)["pass"] is True
    assert result.risk_report["automatic_approval"] is False
