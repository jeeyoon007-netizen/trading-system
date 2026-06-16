"""StockPulse 연구 자동화 오케스트레이터."""

from typing import Any

__all__ = ["ResearchAutomationOrchestrator"]


def __getattr__(name: str) -> Any:
    if name == "ResearchAutomationOrchestrator":
        from orchestrator.service import ResearchAutomationOrchestrator

        return ResearchAutomationOrchestrator
    raise AttributeError(name)
