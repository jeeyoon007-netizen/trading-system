"""Structured MCP tool outputs."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class OutputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class BacktestSummary(OutputModel):
    status: Literal["success"] = "success"
    trades: int = Field(ge=0)
    win_rate: float = Field(ge=0.0, le=1.0)
    profit_factor: float = Field(ge=0.0)
    sharpe: float
    max_drawdown: float = Field(ge=0.0)


class WFOSummary(OutputModel):
    windows: int = Field(ge=0)
    valid_windows: int = Field(ge=0)
    research_gate_passed: bool


class FailureAnalysisOutput(OutputModel):
    status: Literal["success"] = "success"
    report: dict[str, Any]


class FailureSummary(OutputModel):
    total_trades: int = Field(ge=0)
    failed_trades: int = Field(ge=0)
    failure_type_counts: dict[str, int]
    suggested_config_delta: dict[str, float]
    improvement_notes: list[str]


class PipelineSummary(OutputModel):
    status: Literal["success"] = "success"
    config_path: str
    backtest: BacktestSummary
    wfo: WFOSummary
    failure_analysis: FailureSummary
    approval_state_changed: Literal[False] = False


class StrategyEvaluation(OutputModel):
    strategy_path: str
    backtest: BacktestSummary
    wfo: WFOSummary


class ComparisonReport(OutputModel):
    status: Literal["success"] = "success"
    strategy_a: StrategyEvaluation
    strategy_b: StrategyEvaluation
    metric_deltas_b_minus_a: dict[str, float]
    leaders: dict[str, Literal["strategy_a", "strategy_b", "tie"]]


class ProjectState(OutputModel):
    current_version: str
    current_phase: str
    research_gate_status: Literal["passed", "failed", "unknown"]
    research_gate_passed: bool | None
    recent_execution_metrics: dict[str, Any]
    latest_run_id: str | None = None
    latest_run_status: str | None = None


class OptimizationOutput(OutputModel):
    best_candidate: dict[str, Any]
    top_candidates: list[dict[str, Any]]
    study_summary: dict[str, Any]


class MonteCarloOutput(OutputModel):
    score: float = Field(ge=0.0, le=100.0)
    passed: bool = Field(alias="pass")
    summary: dict[str, Any]
    risk_report: dict[str, Any]


class ResearchExperimentOutput(OutputModel):
    experiment_id: str
    top_candidates: list[dict[str, Any]]
    report_path: str
    recommendation: dict[str, Any]
