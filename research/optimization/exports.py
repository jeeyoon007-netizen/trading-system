"""Atomic candidate artifact exports."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable


def export_candidates(
    candidates: Iterable[dict[str, Any]],
    output_dir: Path,
) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    selected = list(candidates)[:20]
    exported: list[Path] = []
    for rank, candidate in enumerate(selected, start=1):
        path = output_dir / f"candidate_{rank:03d}.json"
        payload = {"rank": rank, **candidate}
        _atomic_write_json(path, payload)
        exported.append(path)

    active_names = {path.name for path in exported}
    for stale in output_dir.glob("candidate_*.json"):
        if stale.name not in active_names:
            stale.unlink()
    return exported


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temporary, path)
