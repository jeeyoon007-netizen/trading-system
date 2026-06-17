from __future__ import annotations

from types import SimpleNamespace
from pathlib import Path
import shutil

import pytest

from research_mcp_server.adapter import ResearchLayerAdapter


def adapter_without_import() -> ResearchLayerAdapter:
    adapter = object.__new__(ResearchLayerAdapter)
    adapter.paths = SimpleNamespace(
        resolve_directory=lambda value, label: SimpleNamespace(),
        assert_within_root=lambda path, label: None,
    )
    return adapter


def test_live_data_mode_is_rejected():
    adapter = adapter_without_import()
    config = SimpleNamespace(
        market_analysis=SimpleNamespace(data_mode="live")
    )

    with pytest.raises(PermissionError, match="simulation"):
        adapter._assert_read_only_config(config)


def test_simulation_data_mode_is_allowed():
    adapter = adapter_without_import()
    config = SimpleNamespace(
        market_analysis=SimpleNamespace(data_mode="simulation"),
        data_dir="data/raw",
        output_dir="outputs",
        target_stocks=[],
        timeframe="15m",
    )

    adapter._assert_read_only_config(config)


def test_research_gate_loader_prefers_new_field():
    value = ResearchLayerAdapter._research_gate_value(
        {
            "research_gate_passed": True,
            "deployment_approved": False,
        },
        {},
    )

    assert value is True


def test_research_gate_loader_reads_legacy_artifacts():
    assert (
        ResearchLayerAdapter._research_gate_value(
            {"deployment_approved": False},
            {},
        )
        is False
    )
    assert (
        ResearchLayerAdapter._research_gate_value(
            {},
            {"metrics": {"strategy_approved": True}},
        )
        is True
    )


def test_current_artifact_paths_are_relative_to_outputs():
    adapter = adapter_without_import()
    adapter.paths = SimpleNamespace(
        resolve_json=lambda value, label: value,
    )
    adapter._read_json_if_exists = lambda path: {"path": path}

    strategy = adapter._current_strategy({"run_path": "runs/run-1"})
    manifest = adapter._current_manifest(
        {"manifest": "runs/run-1/manifest.json"}
    )

    assert strategy["path"] == "outputs/runs/run-1/strategy.json"
    assert manifest["path"] == "outputs/runs/run-1/manifest.json"


@pytest.mark.parametrize(
    ("scheme", "expected_hash"),
    [
        ("resolved_config_v1", "resolved-hash"),
        ("file_bytes_v1", "file-hash"),
    ],
)
def test_strategy_provenance_uses_declared_hash_scheme(
    monkeypatch,
    scheme,
    expected_hash,
):
    adapter = adapter_without_import()
    adapter.pipeline = SimpleNamespace(
        resolved_config_hash=lambda config: "resolved-hash",
        build_data_manifest=lambda config: ([], "data-hash"),
    )
    monkeypatch.setattr(adapter, "_sha256", lambda path: "file-hash")
    strategy = SimpleNamespace(
        config_hash_scheme=scheme,
        config_hash=expected_hash,
        data_hash="data-hash",
        market_data_mode="simulation",
        target_stocks=["TEST"],
    )
    config = SimpleNamespace(
        market_analysis=SimpleNamespace(data_mode="simulation"),
        target_stocks=["TEST"],
    )

    adapter._verify_strategy_provenance(
        strategy,
        Path("config.json"),
        config,
    )


@pytest.mark.parametrize("scheme", ["resolved_config_v1", "file_bytes_v1"])
def test_strategy_provenance_rejects_hash_mismatch(monkeypatch, scheme):
    adapter = adapter_without_import()
    adapter.pipeline = SimpleNamespace(
        resolved_config_hash=lambda config: "resolved-hash",
        build_data_manifest=lambda config: ([], "data-hash"),
    )
    monkeypatch.setattr(adapter, "_sha256", lambda path: "file-hash")
    strategy = SimpleNamespace(
        config_hash_scheme=scheme,
        config_hash="wrong-hash",
        data_hash="data-hash",
        market_data_mode="simulation",
        target_stocks=["TEST"],
    )
    config = SimpleNamespace(
        market_analysis=SimpleNamespace(data_mode="simulation"),
        target_stocks=["TEST"],
    )

    with pytest.raises(ValueError, match="config_hash"):
        adapter._verify_strategy_provenance(
            strategy,
            Path("config.json"),
            config,
        )


def test_korean_project_state_metadata_is_read():
    state_root = Path("tests") / "_state_tmp"
    shutil.rmtree(state_root, ignore_errors=True)
    state_root.mkdir(parents=True)
    try:
        (state_root / "project_state.md").write_text(
            "stockpulse_version: 0.4.1\n"
            "stockpulse_current_phase: Stage 3\n\n"
            "# 한국어 상태 문서\n",
            encoding="utf-8",
        )
        adapter = object.__new__(ResearchLayerAdapter)
        adapter.research_root = state_root.resolve()

        assert adapter._read_state_version() == "0.4.1"
        assert adapter._read_current_phase() == "Stage 3"
    finally:
        shutil.rmtree(state_root, ignore_errors=True)
