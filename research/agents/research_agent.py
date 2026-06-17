"""StockPulse 연구 실험을 계획부터 보고까지 조정한다."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

from agents.experiment_evaluator import ExperimentEvaluator
from agents.experiment_executor import (
    ExperimentExecutor,
    ResearchToolClient,
)
from agents.experiment_planner import ExperimentPlanner
from agents.experiment_reporter import (
    ExperimentReporter,
    build_report,
)


class ResearchAgent:
    """거래, 배포, 승인 권한이 없는 연구 전용 오케스트레이터."""

    def __init__(
        self,
        *,
        research_root: Path,
        tool_client: ResearchToolClient,
    ) -> None:
        self.research_root = research_root.resolve()
        self.tool_client = tool_client
        self.planner = ExperimentPlanner(self.research_root)
        self.evaluator = ExperimentEvaluator()

    def run(
        self,
        *,
        objective: str,
        budget: int,
    ) -> dict[str, Any]:
        experiment_id = str(uuid4())
        plan = self.planner.create_plan(
            experiment_id=experiment_id,
            objective=objective,
            budget=budget,
        )
        reporter = ExperimentReporter(
            self.research_root,
            experiment_id,
        )
        reporter.write_plan(plan)
        reporter.log_action(
            action="create_experiment_plan",
            status="success",
            details={
                "plan_path": str(reporter.plan_path),
                "objective": plan["objective"],
                "budget": budget,
            },
        )

        executor = ExperimentExecutor(
            research_root=self.research_root,
            tool_client=self.tool_client,
            action_logger=reporter.log_action,
        )
        try:
            execution_result = executor.execute(plan)
            execution = {
                "project_state": execution_result.project_state,
                "optimization": execution_result.optimization,
                "candidates": execution_result.candidates,
                "errors": execution_result.errors,
            }
            evaluation = self.evaluator.evaluate(
                execution_result.candidates
            )
            reporter.write_score(evaluation)
            reporter.log_action(
                action="calculate_experiment_score",
                status="success",
                details={
                    "score_path": str(reporter.score_path),
                    "ranked_candidates": len(
                        evaluation["rankings"]
                    ),
                },
            )
            report = build_report(
                plan=plan,
                execution=execution,
                evaluation=evaluation,
                status="completed",
            )
            reporter.write_report(report)
            reporter.log_action(
                action="generate_experiment_report",
                status="success",
                details={"report_path": str(reporter.report_path)},
            )
        except Exception as exc:
            execution = locals().get(
                "execution",
                {
                    "project_state": {},
                    "optimization": {},
                    "candidates": [],
                    "errors": [],
                },
            )
            evaluation = locals().get(
                "evaluation",
                {
                    "rankings": [],
                    "recommendation": {
                        "candidate_id": None,
                        "experiment_score": None,
                        "disposition": "no_candidate_recommended",
                        "advisory_only": True,
                        "approved": False,
                    },
                },
            )
            error = {
                "type": type(exc).__name__,
                "message": str(exc),
            }
            report = build_report(
                plan=plan,
                execution=execution,
                evaluation=evaluation,
                status="failed",
                error=error,
            )
            reporter.write_report(report)
            reporter.log_action(
                action="research_experiment",
                status="failed",
                details=error,
            )
            raise

        return {
            "experiment_id": experiment_id,
            "top_candidates": evaluation["rankings"],
            "report_path": str(reporter.report_path),
            "recommendation": evaluation["recommendation"],
        }
