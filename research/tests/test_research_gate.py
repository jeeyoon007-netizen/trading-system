from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import polars as pl
import pytest

from schemas import ResearchConfig
from validation.research_gate import (
    build_dataset_lineage,
    build_gate_summary,
    evaluate_preflight,
)


@pytest.fixture
def gate_tmp_path():
    path = Path("tests") / "_research_gate_tmp" / str(uuid4())
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _config(
    *,
    profile: str = "historical_real",
    data_mode: str = "live",
) -> ResearchConfig:
    return ResearchConfig(
        execution_profile=profile,
        target_stocks=["TEST"],
        data_source={
            "source": (
                "REAL_VENDOR"
                if profile == "historical_real"
                else "SYNTHETIC_GENERATOR"
            ),
            "adjustment": "split_adjusted",
        },
        market_analysis={
            "data_mode": data_mode,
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
    )


def _lineage(
    *,
    source: str = "REAL_VENDOR",
    start: str = "2025-01-01T00:00:00",
    end: str = "2025-12-31T00:00:00",
) -> dict:
    return {
        "source": source,
        "adjustment": "split_adjusted",
        "date_range": {"start": start, "end": end},
        "sha256": "data-hash",
    }


def _preflight(*, ready: bool = True) -> dict:
    return {
        "ready": ready,
        "status": "ready" if ready else "not_run",
        "possible_oos_windows": 8 if ready else 0,
        "required_oos_windows": 3,
        "reasons": [] if ready else ["period_insufficient"],
    }


def _window(status: str = "valid") -> SimpleNamespace:
    return SimpleNamespace(status=status)


def _wfo(
    *,
    valid_windows: int = 3,
    statuses: tuple[str, ...] = ("valid", "valid", "valid"),
    passed: bool = True,
) -> SimpleNamespace:
    return SimpleNamespace(
        windows=[_window(status) for status in statuses],
        valid_windows=valid_windows,
        total_oos_trades=12,
        avg_profit_factor=1.4,
        research_gate_passed=passed,
    )


def _result() -> SimpleNamespace:
    return SimpleNamespace(
        trades=[object()] * 12,
        sharpe_ratio=1.2,
        max_drawdown=0.08,
    )


def test_simulation_artifact_cannot_pass_real_gate():
    summary = build_gate_summary(
        config=_config(profile="simulation", data_mode="simulation"),
        lineage=_lineage(source="SYNTHETIC_GENERATOR"),
        preflight=_preflight(),
        wfo_summary=_wfo(),
        result=_result(),
        robustness={"pass": True, "score": 80},
    )

    assert summary["research_gate_passed"] is False
    assert "simulation_profile" in summary["gate_reasons"]
    assert "synthetic_source" in summary["gate_reasons"]


def test_historical_profile_rejects_simulated_market_analysis():
    summary = build_gate_summary(
        config=_config(data_mode="simulation"),
        lineage=_lineage(),
        preflight=_preflight(),
        wfo_summary=_wfo(),
        result=_result(),
        robustness={"pass": True, "score": 80},
    )

    assert summary["research_gate_passed"] is False
    assert "simulated_market_analysis" in summary["gate_reasons"]


def test_period_shortage_is_not_run():
    config = _config()
    preflight = evaluate_preflight(
        config,
        _lineage(
            start="2025-01-01T00:00:00",
            end="2025-03-01T00:00:00",
        ),
    )
    summary = build_gate_summary(
        config=config,
        lineage=_lineage(),
        preflight=preflight,
        wfo_summary=None,
        result=None,
        robustness=None,
    )

    assert preflight["ready"] is False
    assert summary["validation_status"] == "not_run"
    assert "period_insufficient" in summary["gate_reasons"]


def test_oos_window_shortage_is_explicit():
    summary = build_gate_summary(
        config=_config(),
        lineage=_lineage(),
        preflight=_preflight(),
        wfo_summary=_wfo(valid_windows=2, passed=False),
        result=_result(),
        robustness={"pass": True, "score": 80},
    )

    assert "oos_windows_insufficient" in summary["gate_reasons"]
    assert summary["research_gate_passed"] is False


def test_trade_shortage_is_explicit():
    summary = build_gate_summary(
        config=_config(),
        lineage=_lineage(),
        preflight=_preflight(),
        wfo_summary=_wfo(
            valid_windows=2,
            statuses=("valid", "insufficient_data", "valid"),
            passed=False,
        ),
        result=_result(),
        robustness={"pass": True, "score": 80},
    )

    assert "trades_per_window_insufficient" in summary["gate_reasons"]


def test_validation_pass_and_fail_are_connected_to_gate():
    passed = build_gate_summary(
        config=_config(),
        lineage=_lineage(),
        preflight=_preflight(),
        wfo_summary=_wfo(),
        result=_result(),
        robustness={"pass": True, "score": 80},
    )
    failed = build_gate_summary(
        config=_config(),
        lineage=_lineage(),
        preflight=_preflight(),
        wfo_summary=_wfo(),
        result=_result(),
        robustness={"pass": False, "score": 60},
    )

    assert passed["research_gate_passed"] is True
    assert passed["next_stage_allowed"] is True
    assert failed["research_gate_passed"] is False
    assert "validation_failed" in failed["gate_reasons"]


def test_manifest_source_and_hash_are_forwarded(gate_tmp_path: Path):
    manifest_path = gate_tmp_path / "source.json"
    manifest_path.write_text(
        json.dumps({"schema_version": "1.0.0", "source": "REAL_VENDOR"}),
        encoding="utf-8",
    )
    config = _config()
    config.data_source.manifest_path = "source.json"
    start = datetime(2025, 1, 1)
    frame = pl.DataFrame(
        {
            "timestamp": [start, start + timedelta(days=1)],
            "open": [100.0, 101.0],
            "high": [101.0, 102.0],
            "low": [99.0, 100.0],
            "close": [100.0, 101.0],
            "volume": [1000.0, 1100.0],
        }
    )

    lineage = build_dataset_lineage(
        research_root=gate_tmp_path,
        config=config,
        entries=[{"stock_code": "TEST", "sha256": "file-hash"}],
        aggregate_sha256="aggregate-hash",
        stock_dfs={"TEST": frame},
    )

    assert lineage["source"] == "REAL_VENDOR"
    assert lineage["adjustment"] == "split_adjusted"
    assert lineage["sha256"] == "aggregate-hash"
    assert lineage["upstream_manifest"]["sha256"]
