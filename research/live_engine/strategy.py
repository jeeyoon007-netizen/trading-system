"""Live Engine strategy artifact 검증."""

from __future__ import annotations

import hashlib
from pathlib import Path

from live_engine.models import ExecutionMode
from live_engine.operational import ActiveDeployment, DeploymentEnvironment
from schemas import StrategyConfig

SUPPORTED_SCHEMA_VERSIONS = {"3.0.0"}


def validate_strategy_artifact(
    artifact: StrategyConfig | dict | str | Path,
    *,
    execution_mode: ExecutionMode,
    expected_code_version: str,
) -> StrategyConfig:
    if isinstance(artifact, StrategyConfig):
        strategy = artifact
    elif isinstance(artifact, dict):
        strategy = StrategyConfig.model_validate(artifact)
    else:
        path = Path(artifact)
        strategy = StrategyConfig.model_validate_json(
            path.read_text(encoding="utf-8")
        )

    if strategy.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(
            f"unsupported strategy schema_version: {strategy.schema_version}"
        )
    if strategy.code_version != expected_code_version:
        raise ValueError(
            "strategy code_version mismatch: "
            f"{strategy.code_version} != {expected_code_version}"
        )
    if (
        execution_mode == ExecutionMode.REAL
        and strategy.market_data_mode == "simulation"
    ):
        raise ValueError("simulation strategy cannot run with a real broker")
    return strategy


def load_active_deployment_strategy(
    deployment: ActiveDeployment,
    *,
    artifact_root: str | Path,
    execution_mode: ExecutionMode,
    expected_code_version: str,
) -> StrategyConfig:
    if deployment.status.value != "active":
        raise ValueError("deployment is not active")
    root = Path(artifact_root).resolve()
    path = (root / deployment.artifact_path).resolve()
    if root != path and root not in path.parents:
        raise ValueError("strategy artifact path escapes artifact root")
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    if digest != deployment.sha256:
        raise ValueError(
            "strategy artifact hash mismatch: "
            f"{digest} != {deployment.sha256}"
        )
    strategy = validate_strategy_artifact(
        StrategyConfig.model_validate_json(payload),
        execution_mode=execution_mode,
        expected_code_version=expected_code_version,
    )
    if strategy.run_id != deployment.run_id:
        raise ValueError("strategy run_id does not match active deployment")
    if strategy.schema_version != deployment.schema_version:
        raise ValueError("strategy schema_version does not match deployment")
    if strategy.code_version != deployment.code_version:
        raise ValueError("strategy code_version does not match deployment")
    if strategy.market_data_mode != deployment.market_data_mode:
        raise ValueError("strategy market_data_mode does not match deployment")
    if (
        deployment.environment == DeploymentEnvironment.PRODUCTION
        and (
            not deployment.research_gate_passed
            or deployment.approval_status.value != "approved"
            or deployment.approved_by is None
            or deployment.approved_at is None
            or deployment.market_data_mode == "simulation"
        )
    ):
        raise ValueError("active production deployment is not eligible")
    return strategy
