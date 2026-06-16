"""허용된 MCP 연구 도구만 호출하여 실험 계획을 실행한다."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol


ALLOWED_TOOLS = {
    "get_project_state",
    "run_optuna",
    "run_montecarlo",
    "compare_strategy",
}


class ResearchToolClient(Protocol):
    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> Any:
        """MCP 도구와 동일한 이름 및 인자로 호출한다."""


@dataclass
class ExecutionResult:
    project_state: dict[str, Any] = field(default_factory=dict)
    optimization: dict[str, Any] = field(default_factory=dict)
    candidates: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)


class ExperimentExecutor:
    """도구 오케스트레이션 외의 연구 계산을 수행하지 않는다."""

    def __init__(
        self,
        *,
        research_root: Path,
        tool_client: ResearchToolClient,
        action_logger: Callable[..., None],
    ) -> None:
        self.research_root = research_root.resolve()
        self.tool_client = tool_client
        self.action_logger = action_logger

    def execute(self, plan: dict[str, Any]) -> ExecutionResult:
        result = ExecutionResult()
        result.project_state = self._call("get_project_state", {})

        optimization = plan["optimization"]
        result.optimization = self._call(
            "run_optuna",
            {
                "trials": int(optimization["budget"]),
                "study_name": str(optimization["study_name"]),
            },
        )
        selected = self._select_candidates(
            result.optimization,
            int(optimization["top_candidates_to_validate"]),
        )
        self.action_logger(
            action="select_top_candidates",
            status="success",
            details={
                "selected_count": len(selected),
                "candidate_ids": [
                    item["candidate"].get("candidate_id")
                    for item in selected
                ],
            },
        )

        baseline_strategy = (
            plan["validation"].get("baseline_strategy_path")
            or _baseline_strategy_path(result.project_state)
        )
        simulations = int(
            plan["validation"]["simulations_per_candidate"]
        )
        for item in selected:
            candidate = item["candidate"]
            candidate_path = item.get("candidate_path")
            record = {
                "candidate": candidate,
                "candidate_path": candidate_path,
                "monte_carlo": None,
                "comparison": None,
                "execution_errors": [],
            }
            if candidate_path is None:
                self._record_candidate_error(
                    record,
                    result,
                    stage="run_montecarlo",
                    reason="candidate_artifact_path_missing",
                )
                result.candidates.append(record)
                continue

            try:
                record["monte_carlo"] = self._call(
                    "run_montecarlo",
                    {
                        "candidate_path": candidate_path,
                        "simulations": simulations,
                    },
                    candidate_id=candidate.get("candidate_id"),
                )
            except Exception as exc:
                self._record_candidate_error(
                    record,
                    result,
                    stage="run_montecarlo",
                    reason=str(exc),
                )

            candidate_strategy = candidate.get("strategy_path")
            if baseline_strategy and isinstance(candidate_strategy, str):
                try:
                    record["comparison"] = self._call(
                        "compare_strategy",
                        {
                            "strategy_a": baseline_strategy,
                            "strategy_b": candidate_strategy,
                        },
                        candidate_id=candidate.get("candidate_id"),
                    )
                except Exception as exc:
                    self._record_candidate_error(
                        record,
                        result,
                        stage="compare_strategy",
                        reason=str(exc),
                    )
            else:
                record["comparison"] = {
                    "status": "skipped",
                    "reason": "comparable_strategy_path_unavailable",
                }
                self.action_logger(
                    action="compare_strategy",
                    status="skipped",
                    candidate_id=candidate.get("candidate_id"),
                    details={
                        "reason": (
                            "comparable_strategy_path_unavailable"
                        )
                    },
                )
            result.candidates.append(record)
        return result

    def _call(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        candidate_id: str | None = None,
    ) -> dict[str, Any]:
        if name not in ALLOWED_TOOLS:
            raise PermissionError(f"tool is not allowed: {name}")
        self.action_logger(
            action=name,
            status="started",
            candidate_id=candidate_id,
            details={"arguments": arguments},
        )
        try:
            raw = self.tool_client.call_tool(name, arguments)
            payload = _to_mapping(raw)
        except Exception as exc:
            self.action_logger(
                action=name,
                status="failed",
                candidate_id=candidate_id,
                details={
                    "arguments": arguments,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                },
            )
            raise
        self.action_logger(
            action=name,
            status="success",
            candidate_id=candidate_id,
            details={"result_summary": _result_summary(name, payload)},
        )
        return payload

    def _select_candidates(
        self,
        optimization: dict[str, Any],
        limit: int,
    ) -> list[dict[str, Any]]:
        raw_candidates = optimization.get("top_candidates", [])
        if not isinstance(raw_candidates, list):
            raise ValueError("run_optuna top_candidates must be a list")
        summary = optimization.get("study_summary", {})
        exported = (
            summary.get("exported_files", [])
            if isinstance(summary, dict)
            else []
        )
        if not isinstance(exported, list):
            exported = []

        selected: list[dict[str, Any]] = []
        for index, candidate in enumerate(raw_candidates[:limit]):
            if not isinstance(candidate, dict):
                continue
            candidate_path = candidate.get("candidate_path")
            if not isinstance(candidate_path, str) and index < len(exported):
                candidate_path = str(exported[index])
            selected.append(
                {
                    "candidate": candidate,
                    "candidate_path": candidate_path,
                }
            )
        return selected

    def _record_candidate_error(
        self,
        record: dict[str, Any],
        result: ExecutionResult,
        *,
        stage: str,
        reason: str,
    ) -> None:
        error = {
            "candidate_id": record["candidate"].get("candidate_id"),
            "stage": stage,
            "reason": reason,
        }
        record["execution_errors"].append(error)
        result.errors.append(error)
        self.action_logger(
            action=stage,
            status="failed",
            candidate_id=record["candidate"].get("candidate_id"),
            details={"reason": reason},
        )


def _to_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        payload = model_dump(mode="json", by_alias=True)
        if isinstance(payload, dict):
            return payload
    raise TypeError("tool result must be a mapping or Pydantic model")


def _baseline_strategy_path(project_state: dict[str, Any]) -> str | None:
    value = project_state.get("current_strategy_path")
    return value if isinstance(value, str) and value else None


def _result_summary(
    name: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    if name == "run_optuna":
        return {
            "candidate_count": len(payload.get("top_candidates", [])),
            "study_summary": payload.get("study_summary", {}),
        }
    if name == "run_montecarlo":
        return {
            "score": payload.get("score"),
            "pass": payload.get("pass"),
            "candidate_id": payload.get("summary", {}).get(
                "candidate_id"
            ),
        }
    if name == "compare_strategy":
        return {
            "leaders": payload.get("leaders", {}),
            "metric_deltas_b_minus_a": payload.get(
                "metric_deltas_b_minus_a",
                {},
            ),
        }
    return payload
