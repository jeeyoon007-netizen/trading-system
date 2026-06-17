"""Register StockPulse research workflow tools."""

from __future__ import annotations

from typing import Annotated

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from research_mcp_server.models import (
    BacktestSummary,
    ComparisonReport,
    FailureAnalysisOutput,
    MonteCarloOutput,
    OptimizationOutput,
    PipelineSummary,
    ProjectState,
    ResearchExperimentOutput,
    WFOSummary,
)
from research_mcp_server.service import ResearchService


def register_research_tools(
    mcp: FastMCP,
    service: ResearchService,
) -> None:
    """Register the current read-only tool set on a FastMCP server."""

    @mcp.tool()
    def run_backtest(strategy_path: str) -> BacktestSummary:
        """Run the existing StockPulse backtest for a strategy artifact."""
        return service.run_backtest(strategy_path)

    @mcp.tool()
    def run_wfo(strategy_path: str) -> WFOSummary:
        """Run the existing walk-forward optimization implementation."""
        return service.run_wfo(strategy_path)

    @mcp.tool()
    def run_pipeline(config_path: str) -> PipelineSummary:
        """Run the research pipeline in memory without changing approval state."""
        return service.run_pipeline(config_path)

    @mcp.tool()
    def run_failure_analysis(
        strategy_path: str,
    ) -> FailureAnalysisOutput:
        """Run the existing failure analysis engine on backtest trades."""
        return service.run_failure_analysis(strategy_path)

    @mcp.tool()
    def run_optuna(
        trials: Annotated[int, Field(ge=1, le=10_000)] = 100,
        study_name: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$",
            ),
        ] = "default_study",
    ) -> OptimizationOutput:
        """Discover and rank research candidates through existing WFO."""
        return service.run_optuna(
            trials=trials,
            study_name=study_name,
        )

    @mcp.tool()
    def run_montecarlo(
        candidate_path: str,
        simulations: Annotated[
            int,
            Field(ge=1, le=100_000),
        ] = 1000,
    ) -> MonteCarloOutput:
        """Stress-test a research candidate without changing approval."""
        return service.run_montecarlo(
            candidate_path=candidate_path,
            simulations=simulations,
        )

    @mcp.tool()
    def compare_strategy(
        strategy_a: str,
        strategy_b: str,
    ) -> ComparisonReport:
        """Compare two strategies using the same existing research engines."""
        return service.compare_strategy(strategy_a, strategy_b)

    @mcp.tool()
    def get_project_state() -> ProjectState:
        """Read version, phase, Research gate, and run metrics."""
        return service.get_project_state()

    @mcp.tool()
    def run_research_experiment(
        objective: Annotated[
            str,
            Field(min_length=1, max_length=500),
        ],
        budget: Annotated[int, Field(ge=1, le=10_000)] = 100,
    ) -> ResearchExperimentOutput:
        """기존 연구 도구만 사용하여 연구 실험을 계획하고 평가한다."""
        return service.run_research_experiment(
            objective=objective,
            budget=budget,
        )
