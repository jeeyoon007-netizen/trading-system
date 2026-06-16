"""Filesystem boundaries for the read-only MCP server."""

from __future__ import annotations

import os
from pathlib import Path


class PathPolicy:
    """Resolve tool inputs without allowing access outside Research Layer."""

    def __init__(self, research_root: Path) -> None:
        root = research_root.expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Research Layer root does not exist: {root}")
        self.research_root = root

    def resolve_json(self, value: str, *, label: str) -> Path:
        if not value or "\x00" in value:
            raise ValueError(f"{label} must be a non-empty path")
        candidate = Path(value).expanduser()
        if not candidate.is_absolute():
            candidate = self.research_root / candidate
        resolved = candidate.resolve(strict=True)
        self.assert_within_root(resolved, label=label)
        if not resolved.is_file() or resolved.suffix.lower() != ".json":
            raise ValueError(f"{label} must reference an existing JSON file")
        return resolved

    def resolve_directory(self, value: str, *, label: str) -> Path:
        if not value or "\x00" in value:
            raise ValueError(f"{label} must be a non-empty path")
        candidate = Path(value).expanduser()
        if not candidate.is_absolute():
            candidate = self.research_root / candidate
        resolved = candidate.resolve(strict=True)
        self.assert_within_root(resolved, label=label)
        if not resolved.is_dir():
            raise ValueError(f"{label} must reference an existing directory")
        return resolved

    def assert_within_root(self, path: Path, *, label: str) -> None:
        root_text = os.path.normcase(str(self.research_root))
        path_text = os.path.normcase(str(path))
        try:
            common = os.path.commonpath((root_text, path_text))
        except ValueError as exc:
            raise ValueError(f"{label} is outside the Research Layer") from exc
        if common != root_text:
            raise ValueError(f"{label} is outside the Research Layer")
