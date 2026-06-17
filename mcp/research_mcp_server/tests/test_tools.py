from __future__ import annotations

import asyncio

from research_mcp_server.server import create_server


class StubService:
    pass


def test_all_required_tools_are_registered():
    server = create_server(service=StubService())
    tools = asyncio.run(server.list_tools())
    names = {tool.name for tool in tools}

    assert names == {
        "run_backtest",
        "run_wfo",
        "run_pipeline",
        "run_failure_analysis",
        "run_optuna",
        "run_montecarlo",
        "compare_strategy",
        "get_project_state",
        "run_research_experiment",
    }
