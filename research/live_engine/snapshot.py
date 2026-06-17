"""Engine snapshot의 원자적 JSON 저장."""

from __future__ import annotations

import os
from pathlib import Path

from live_engine.models import EngineSnapshot


class SnapshotStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def save(self, snapshot: EngineSnapshot) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(
            snapshot.model_dump_json(indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, self.path)

    def load(self) -> EngineSnapshot:
        return EngineSnapshot.model_validate_json(
            self.path.read_text(encoding="utf-8")
        )

    def exists(self) -> bool:
        return self.path.is_file()
