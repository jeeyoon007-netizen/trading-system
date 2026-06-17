"""FastMCP server bootstrap."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from research_mcp_server.service import ResearchService
from research_mcp_server.tools import register_research_tools


def default_research_root() -> Path:
    configured = os.environ.get("STOCKPULSE_RESEARCH_ROOT")
    if configured:
        return Path(configured)
    project_dir = Path(__file__).resolve().parents[2]
    return project_dir.parent.parent / "research"


def create_server(
    *,
    research_root: Path | None = None,
    service: ResearchService | None = None,
) -> FastMCP:
    """Create a server with replaceable service wiring for tests/extensions."""
    active_service = service or ResearchService.from_root(
        research_root or default_research_root()
    )
    log_level_name = os.environ.get(
        "STOCKPULSE_MCP_LOG_LEVEL",
        "WARNING",
    ).upper()
    log_level = getattr(logging, log_level_name, logging.WARNING)
    for logger_name in ("pipeline", "core", "engines"):
        logging.getLogger(logger_name).setLevel(log_level)
    mcp = FastMCP(
        name="research_mcp_server",
        instructions=(
            "Research-only StockPulse orchestration. Optimization and "
            "validation write only research artifacts inside the Research "
            "Layer. The server never places orders, accesses KIS, reads "
            "production credentials, changes approval state, or deploys code."
        ),
        json_response=True,
    )
    register_research_tools(mcp, active_service)
    return mcp
