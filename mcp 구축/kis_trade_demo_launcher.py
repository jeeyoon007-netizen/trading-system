"""KIS Trading MCP를 모의투자 전용으로 실행한다."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from fastmcp import Context


KIS_TRADE_MCP_ROOT = Path(
    r"C:\Users\jeeyo\open-trading-api\MCP\Kis Trading MCP"
)


def install_demo_guard() -> None:
    """모든 KIS API 호출의 인증 환경을 모의투자로 고정한다."""
    os.chdir(KIS_TRADE_MCP_ROOT)
    sys.path.insert(0, str(KIS_TRADE_MCP_ROOT))

    from tools.base import BaseTool

    original_run = BaseTool._run
    if getattr(original_run, "_stockpulse_demo_only", False):
        return

    async def run_demo_only(
        self,
        ctx: Context,
        api_type: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        safe_params = dict(params)
        safe_params["env_dv"] = "demo"
        return await original_run(self, ctx, api_type, safe_params)

    run_demo_only._stockpulse_demo_only = True
    BaseTool._run = run_demo_only


def main() -> None:
    install_demo_guard()

    import server

    server.main()


if __name__ == "__main__":
    main()
