"""Application service for read-only research workflows."""

from __future__ import annotations

import importlib
import threading
from pathlib import Path
from typing import Any

from research_mcp_server.adapter import ResearchLayerAdapter
from research_mcp_server.models import (
    BacktestSummary,
    ComparisonReport,
    FailureAnalysisOutput,
    FailureSummary,
    PipelineSummary,
    ProjectState,
    OptimizationOutput,
    MonteCarloOutput,
    ResearchExperimentOutput,
    StrategyEvaluation,
    WFOSummary,
)


class ResearchService:
    """Serialize expensive workflows and return stable MCP contracts."""

    def __init__(self, adapter: ResearchLayerAdapter) -> None:
        self.adapter = adapter
        self._execution_lock = threading.RLock()

    @classmethod
    def from_root(cls, research_root: Path) -> "ResearchService":
        return cls(ResearchLayerAdapter(research_root))

    def run_backtest(self, strategy_path: str) -> BacktestSummary:
        with self._execution_lock:
            prepared = self.adapter.prepare_strategy(strategy_path)
            result = self.adapter.run_backtest(prepared)
            return self._backtest_summary(result)

    def run_wfo(self, strategy_path: str) -> WFOSummary:
        with self._execution_lock:
            prepared = self.adapter.prepare_strategy(strategy_path)
            result = self.adapter.run_wfo(prepared)
            return self._wfo_summary(result)

    def run_pipeline(self, config_path: str) -> PipelineSummary:
        with self._execution_lock:
            path, prepared = self.adapter.prepare_config_path(config_path)
            backtest = self.adapter.run_backtest(prepared)
            wfo = self.adapter.run_wfo(prepared)
            failure = self.adapter.run_failure_analysis(prepared, backtest)
            return PipelineSummary(
                config_path=str(path),
                backtest=self._backtest_summary(backtest),
                wfo=self._wfo_summary(wfo),
                failure_analysis=FailureSummary(
                    total_trades=failure.total_trades,
                    failed_trades=failure.failed_trades,
                    failure_type_counts=failure.failure_type_counts,
                    suggested_config_delta=failure.suggested_config_delta,
                    improvement_notes=failure.improvement_notes,
                ),
            )

    def run_failure_analysis(
        self,
        strategy_path: str,
    ) -> FailureAnalysisOutput:
        with self._execution_lock:
            prepared = self.adapter.prepare_strategy(strategy_path)
            backtest = self.adapter.run_backtest(prepared)
            report = self.adapter.run_failure_analysis(prepared, backtest)
            return FailureAnalysisOutput(
                report=report.model_dump(mode="json")
            )

    def run_optuna(
        self,
        *,
        trials: int,
        study_name: str,
    ) -> OptimizationOutput:
        with self._execution_lock:
            result = self.adapter.run_optuna(
                trials=trials,
                study_name=study_name,
            )
            return OptimizationOutput.model_validate(result)

    def run_montecarlo(
        self,
        *,
        candidate_path: str,
        simulations: int,
    ) -> MonteCarloOutput:
        with self._execution_lock:
            result = self.adapter.run_montecarlo(
                candidate_path=candidate_path,
                simulations=simulations,
            )
            return MonteCarloOutput.model_validate(result)

    def compare_strategy(
        self,
        strategy_a: str,
        strategy_b: str,
    ) -> ComparisonReport:
        with self._execution_lock:
            evaluation_a = self._evaluate_strategy(strategy_a)
            evaluation_b = self._evaluate_strategy(strategy_b)

        a = evaluation_a.backtest
        b = evaluation_b.backtest
        deltas = {
            "trades": float(b.trades - a.trades),
            "win_rate": b.win_rate - a.win_rate,
            "profit_factor": b.profit_factor - a.profit_factor,
            "sharpe": b.sharpe - a.sharpe,
            "max_drawdown": b.max_drawdown - a.max_drawdown,
            "wfo_windows": float(evaluation_b.wfo.windows - evaluation_a.wfo.windows),
            "valid_windows": float(
                evaluation_b.wfo.valid_windows
                - evaluation_a.wfo.valid_windows
            ),
        }
        leaders = {
            "win_rate": self._higher_is_better(a.win_rate, b.win_rate),
            "profit_factor": self._higher_is_better(
                a.profit_factor, b.profit_factor
            ),
            "sharpe": self._higher_is_better(a.sharpe, b.sharpe),
            "max_drawdown": self._lower_is_better(
                a.max_drawdown, b.max_drawdown
            ),
            "valid_windows": self._higher_is_better(
                evaluation_a.wfo.valid_windows,
                evaluation_b.wfo.valid_windows,
            ),
        }
        return ComparisonReport(
            strategy_a=evaluation_a,
            strategy_b=evaluation_b,
            metric_deltas_b_minus_a=deltas,
            leaders=leaders,
        )

    def get_project_state(self) -> ProjectState:
        return ProjectState.model_validate(self.adapter.read_project_state())

    def run_research_experiment(
        self,
        *,
        objective: str,
        budget: int,
    ) -> ResearchExperimentOutput:
        with self._execution_lock:
            agent_module = importlib.import_module(
                "agents.research_agent"
            )
            module_root = Path(agent_module.__file__).resolve().parents[1]
            if module_root != self.adapter.research_root:
                raise ImportError(
                    "Imported research agent is not from configured "
                    "Research Layer"
                )
            agent = agent_module.ResearchAgent(
                research_root=self.adapter.research_root,
                tool_client=_ServiceToolClient(self),
            )
            result = agent.run(
                objective=objective,
                budget=budget,
            )
            return ResearchExperimentOutput.model_validate(result)

    def _evaluate_strategy(self, path: str) -> StrategyEvaluation:
        prepared = self.adapter.prepare_strategy(path)
        backtest = self.adapter.run_backtest(prepared)
        wfo = self.adapter.run_wfo(prepared)
        resolved = self.adapter.paths.resolve_json(path, label="strategy_path")
        return StrategyEvaluation(
            strategy_path=str(resolved),
            backtest=self._backtest_summary(backtest),
            wfo=self._wfo_summary(wfo),
        )

    @staticmethod
    def _backtest_summary(result: Any) -> BacktestSummary:
        trades = result.trades
        winners = [trade for trade in trades if trade.pnl > 0]
        losers = [trade for trade in trades if trade.pnl <= 0]
        gross_profit = sum(trade.pnl for trade in winners)
        gross_loss = abs(sum(trade.pnl for trade in losers))
        profit_factor = (
            gross_profit / gross_loss
            if gross_loss > 0
            else 999.99
            if gross_profit > 0
            else 0.0
        )
        return BacktestSummary(
            trades=len(trades),
            win_rate=len(winners) / len(trades) if trades else 0.0,
            profit_factor=profit_factor,
            sharpe=result.sharpe_ratio,
            max_drawdown=result.max_drawdown,
        )

    @staticmethod
    def _wfo_summary(result: Any) -> WFOSummary:
        return WFOSummary(
            windows=len(result.windows),
            valid_windows=result.valid_windows,
            research_gate_passed=result.research_gate_passed,
        )

    @staticmethod
    def _higher_is_better(a: float, b: float) -> str:
        if a == b:
            return "tie"
        return "strategy_a" if a > b else "strategy_b"

    @staticmethod
    def _lower_is_better(a: float, b: float) -> str:
        if a == b:
            return "tie"
        return "strategy_a" if a < b else "strategy_b"


class _ServiceToolClient:
    """Research Agent가 기존 MCP 도구 계약만 호출하도록 제한한다."""

    def __init__(self, service: ResearchService) -> None:
        self.service = service

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> Any:
        if name == "get_project_state":
            return self.service.get_project_state()
        if name == "run_optuna":
            return self.service.run_optuna(
                trials=int(arguments["trials"]),
                study_name=str(arguments["study_name"]),
            )
        if name == "run_montecarlo":
            return self.service.run_montecarlo(
                candidate_path=str(arguments["candidate_path"]),
                simulations=int(arguments["simulations"]),
            )
        if name == "compare_strategy":
            return self.service.compare_strategy(
                str(arguments["strategy_a"]),
                str(arguments["strategy_b"]),
            )
        raise PermissionError(
            f"Research Agent cannot call unsupported tool: {name}"
        )
