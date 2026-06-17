"""Example MCP client calls over stdio."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    research_root = project_root.parent.parent / "research"
    current = json.loads(
        (research_root / "outputs" / "current.json").read_text(
            encoding="utf-8"
        )
    )
    strategy = (
        research_root
        / "outputs"
        / current["run_path"]
        / "strategy.json"
    )
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "research_mcp_server"],
        env={
            **os.environ,
            "STOCKPULSE_RESEARCH_ROOT": str(research_root),
        },
    )
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            state = await session.call_tool("get_project_state", {})
            backtest = await session.call_tool(
                "run_backtest",
                {"strategy_path": str(strategy)},
            )
            print(state.structuredContent)
            print(backtest.structuredContent)


if __name__ == "__main__":
    asyncio.run(main())
