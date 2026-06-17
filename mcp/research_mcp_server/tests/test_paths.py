from __future__ import annotations

from pathlib import Path

import pytest

from research_mcp_server.paths import PathPolicy


FIXTURES = Path(__file__).resolve().parent / "fixtures"
ROOT = FIXTURES / "root"


def test_json_path_is_resolved_inside_research_root():
    strategy = ROOT / "strategy.json"
    policy = PathPolicy(ROOT)

    assert policy.resolve_json(
        "strategy.json",
        label="strategy_path",
    ) == strategy.resolve()


def test_path_traversal_is_rejected():
    policy = PathPolicy(ROOT)

    with pytest.raises(ValueError, match="outside"):
        policy.resolve_json("../outside.json", label="strategy_path")


def test_non_json_input_is_rejected():
    policy = PathPolicy(ROOT)

    with pytest.raises(ValueError, match="JSON"):
        policy.resolve_json("strategy.txt", label="strategy_path")


def test_directory_traversal_is_rejected():
    policy = PathPolicy(ROOT)

    with pytest.raises(ValueError, match="outside"):
        policy.resolve_directory("..", label="config.data_dir")
