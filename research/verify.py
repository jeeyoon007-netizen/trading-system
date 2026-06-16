"""Verify that the latest run is successful, current, and internally consistent."""

from __future__ import annotations

import math
import sys
from pathlib import Path

from schemas import (
    ResearchConfig,
    StrategyConfig,
    research_gate_passed_from_artifact,
)
from storage import LocalArtifactStore

SCRIPT_DIR = Path(__file__).resolve().parent


def verify_outputs(
    output_dir: Path | None = None,
    config_path: Path | None = None,
) -> dict:
    output_dir = output_dir or SCRIPT_DIR / "outputs"
    config = ResearchConfig.from_file(config_path or SCRIPT_DIR / "config.json")
    store = LocalArtifactStore(output_dir)
    latest = store.read_json("latest_run.json")
    if latest.get("status") != "success" or not latest.get("success"):
        raise ValueError(
            "latest pipeline run failed or is incomplete: "
            f"{latest.get('run_id')} ({latest.get('status')})"
        )

    current = store.read_json("current.json")
    if current.get("run_id") != latest.get("run_id"):
        raise ValueError("current pointer does not reference the latest run")

    run_key = current["run_path"]
    manifest = store.read_json(f"{run_key}/manifest.json")
    strategy_data = store.read_json(f"{run_key}/strategy.json")
    strategy = StrategyConfig.from_artifact(
        strategy_data,
        legacy_market_data_mode=config.market_analysis.data_mode,
    )
    performance = store.read_frame(f"{run_key}/performance.parquet")
    equity = store.read_frame(f"{run_key}/equity.parquet")

    run_id = latest["run_id"]
    for payload_name, payload in (
        ("latest", latest),
        ("manifest", manifest),
        ("strategy", strategy_data),
    ):
        if payload.get("run_id") != run_id:
            raise ValueError(f"{payload_name} run_id mismatch")

    for field in ("config_hash", "data_hash"):
        expected = manifest[field]
        if latest.get(field) != expected:
            raise ValueError(f"latest {field} mismatch")
        if getattr(strategy, field) != expected:
            raise ValueError(f"strategy {field} mismatch")
        values = performance.get_column(field).unique().to_list()
        if values != [expected]:
            raise ValueError(f"performance {field} mismatch")
    manifest_hash_scheme = manifest.get(
        "config_hash_scheme",
        "file_bytes_v1",
    )
    latest_hash_scheme = latest.get(
        "config_hash_scheme",
        "file_bytes_v1",
    )
    if strategy.config_hash_scheme != manifest_hash_scheme:
        raise ValueError("strategy config_hash_scheme mismatch")
    if latest_hash_scheme != manifest_hash_scheme:
        raise ValueError("latest config_hash_scheme mismatch")

    performance_run_ids = (
        performance.get_column("run_id").unique().to_list()
    )
    equity_run_ids = equity.get_column("run_id").unique().to_list()
    if performance_run_ids != [run_id] or equity_run_ids != [run_id]:
        raise ValueError("Parquet run_id mismatch")
    if performance.is_empty() or equity.is_empty():
        raise ValueError("performance or equity output is empty")

    metrics = manifest["metrics"]
    if len(performance) != metrics["trades"]:
        raise ValueError("manifest trade count mismatch")
    if strategy.wfo_summary.total_oos_trades != metrics["oos_trades"]:
        raise ValueError("manifest OOS trade count mismatch")
    if strategy.wfo_summary.valid_windows != metrics["valid_oos_windows"]:
        raise ValueError("manifest valid-window count mismatch")
    pnl_sum = float(performance.get_column("pnl").sum())
    capital_change = (
        float(metrics["final_capital"])
        - float(metrics["initial_capital"])
    )
    if not math.isclose(
        pnl_sum,
        capital_change,
        rel_tol=1e-9,
        abs_tol=0.01,
    ):
        raise ValueError("trade PnL does not reconcile with final capital")

    validation = manifest.get("validation")
    if isinstance(validation, dict):
        expected_gate = validation.get("research_gate_passed")
        if not isinstance(expected_gate, bool):
            raise ValueError("validation Research gate flag is missing")
        if validation.get("execution_profile") != config.execution_profile:
            raise ValueError("validation execution profile mismatch")
        lineage = manifest.get("data_lineage")
        if not isinstance(lineage, dict):
            raise ValueError("data lineage is missing")
        for field in ("source", "adjustment", "date_range", "sha256"):
            if field not in lineage:
                raise ValueError(f"data lineage {field} is missing")
        if lineage["sha256"] != manifest["data_hash"]:
            raise ValueError("data lineage hash mismatch")
    else:
        expected_gate = (
            metrics["valid_oos_windows"] >= config.wfo.min_oos_windows
            and not strategy.wfo_summary.is_overfit_warning
        )
    if strategy.wfo_summary.research_gate_passed != expected_gate:
        raise ValueError("WFO Research gate flag violates the gate contract")
    if research_gate_passed_from_artifact(current) != expected_gate:
        raise ValueError("current pointer Research gate flag mismatch")
    if research_gate_passed_from_artifact(manifest) != expected_gate:
        raise ValueError("manifest Research gate flag mismatch")

    if strategy.market_data_mode != config.market_analysis.data_mode:
        raise ValueError("strategy market_data_mode mismatch")
    if not strategy.schema_version or not strategy.code_version:
        raise ValueError("strategy artifact version metadata is missing")

    if "schema_version" in strategy_data:
        _reject_legacy_gate_fields(current, manifest, strategy_data)
    return manifest


def _reject_legacy_gate_fields(
    current: dict,
    manifest: dict,
    strategy: dict,
) -> None:
    if "deployment_approved" in current:
        raise ValueError("new current pointer uses legacy deployment field")
    if "strategy_approved" in manifest.get("metrics", {}):
        raise ValueError("new manifest uses legacy approval field")
    if "approved" in strategy.get("wfo_summary", {}):
        raise ValueError("new strategy uses legacy approval field")

def main() -> None:
    try:
        manifest = verify_outputs()
    except Exception as exc:
        print(f"VERIFICATION FAILED: {exc}")
        raise SystemExit(1) from exc
    metrics = manifest["metrics"]
    research_gate_passed = research_gate_passed_from_artifact(manifest)
    print(
        "ALL VERIFICATIONS PASSED "
        f"(run_id={manifest['run_id']}, "
        f"trades={metrics['trades']}, "
        f"valid_oos_windows={metrics['valid_oos_windows']}, "
        f"research_gate_passed={research_gate_passed})"
    )


if __name__ == "__main__":
    main()
