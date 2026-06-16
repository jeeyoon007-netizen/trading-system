"""원격 저장소로 교체 가능한 최소 저장 역할과 로컬 구현."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Protocol

import polars as pl

from storage.keys import validate_storage_key


class DatasetStore(Protocol):
    def read_frame(self, key: str) -> pl.DataFrame: ...

    def write_frame(self, key: str, frame: pl.DataFrame) -> str: ...

    def sha256(self, key: str) -> str: ...

    def size(self, key: str) -> int: ...

    def exists(self, key: str) -> bool: ...


class ArtifactStore(Protocol):
    def read_json(self, key: str) -> dict[str, Any]: ...

    def write_json(self, key: str, payload: dict[str, Any]) -> str: ...

    def read_frame(self, key: str) -> pl.DataFrame: ...

    def write_frame(self, key: str, frame: pl.DataFrame) -> str: ...

    def sha256(self, key: str) -> str: ...

    def exists(self, key: str) -> bool: ...


class LocalDatasetStore:
    """단일 로컬 root 아래 dataset key를 원자적으로 읽고 쓴다."""

    def __init__(
        self,
        root: str | Path,
        *,
        key_prefix: str | None = None,
    ):
        self.root = Path(root).resolve()
        self.key_prefix = (
            validate_storage_key(key_prefix)
            if key_prefix is not None
            else None
        )

    def read_frame(self, key: str) -> pl.DataFrame:
        target = self._path(key)
        _recover_interrupted_replace(target)
        return pl.read_parquet(target)

    def write_frame(self, key: str, frame: pl.DataFrame) -> str:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        _recover_interrupted_replace(target)
        temporary = _temporary_path(target)
        try:
            frame.write_parquet(
                temporary,
                compression="zstd",
                statistics=True,
            )
            written = pl.read_parquet(temporary)
            if not written.equals(frame):
                raise ValueError("Parquet 재검증 결과가 원본 frame과 다릅니다")
            expected_hash = _file_hash(temporary)
            _replace_verified(temporary, target, expected_hash)
            return expected_hash
        finally:
            temporary.unlink(missing_ok=True)

    def sha256(self, key: str) -> str:
        target = self._path(key)
        _recover_interrupted_replace(target)
        return _file_hash(target)

    def size(self, key: str) -> int:
        target = self._path(key)
        _recover_interrupted_replace(target)
        return target.stat().st_size

    def exists(self, key: str) -> bool:
        target = self._path(key)
        _recover_interrupted_replace(target)
        return target.is_file()

    def _path(self, key: str) -> Path:
        validated = validate_storage_key(key)
        if self.key_prefix is not None:
            prefix = f"{self.key_prefix}/"
            if not validated.startswith(prefix):
                raise ValueError(
                    f"dataset key가 {self.key_prefix!r} prefix와 일치하지 않습니다"
                )
            validated = validated[len(prefix):]
        return _resolve_key(self.root, validated)


class LocalArtifactStore:
    """단일 로컬 root 아래 research artifact를 원자적으로 관리한다."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def read_json(self, key: str) -> dict[str, Any]:
        target = self._path(key)
        _recover_interrupted_replace(target)
        payload = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("artifact JSON은 object여야 합니다")
        return payload

    def write_json(self, key: str, payload: dict[str, Any]) -> str:
        data = (
            json.dumps(
                payload,
                indent=2,
                ensure_ascii=False,
                default=str,
            )
        ).encode("utf-8")
        return self._write_bytes(key, data)

    def read_frame(self, key: str) -> pl.DataFrame:
        target = self._path(key)
        _recover_interrupted_replace(target)
        return pl.read_parquet(target)

    def write_frame(self, key: str, frame: pl.DataFrame) -> str:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        _recover_interrupted_replace(target)
        temporary = _temporary_path(target)
        try:
            frame.write_parquet(
                temporary,
                compression="zstd",
                statistics=True,
            )
            written = pl.read_parquet(temporary)
            if not written.equals(frame):
                raise ValueError("artifact Parquet 재검증에 실패했습니다")
            expected_hash = _file_hash(temporary)
            _replace_verified(temporary, target, expected_hash)
            return expected_hash
        finally:
            temporary.unlink(missing_ok=True)

    def sha256(self, key: str) -> str:
        target = self._path(key)
        _recover_interrupted_replace(target)
        return _file_hash(target)

    def exists(self, key: str) -> bool:
        target = self._path(key)
        _recover_interrupted_replace(target)
        return target.is_file()

    def _write_bytes(self, key: str, data: bytes) -> str:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        _recover_interrupted_replace(target)
        temporary = _temporary_path(target)
        expected_hash = hashlib.sha256(data).hexdigest()
        try:
            temporary.write_bytes(data)
            if _file_hash(temporary) != expected_hash:
                raise OSError("artifact 임시 파일 SHA-256 검증에 실패했습니다")
            _replace_verified(temporary, target, expected_hash)
            return expected_hash
        finally:
            temporary.unlink(missing_ok=True)

    def _path(self, key: str) -> Path:
        return _resolve_key(self.root, key)


def _resolve_key(root: Path, key: str) -> Path:
    validated = validate_storage_key(key)
    resolved = root.joinpath(*validated.split("/")).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"storage root 외부 key입니다: {key!r}")
    return resolved


def _temporary_path(target: Path) -> Path:
    handle = tempfile.NamedTemporaryFile(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
        delete=False,
    )
    handle.close()
    return Path(handle.name)


def _replace_verified(
    temporary: Path,
    target: Path,
    expected_hash: str,
) -> None:
    backup = target.with_name(f"{target.name}.bak")
    backup.unlink(missing_ok=True)
    moved_original = False
    installed_temporary = False
    try:
        if target.exists():
            os.replace(target, backup)
            moved_original = True
        os.replace(temporary, target)
        installed_temporary = True
        if _file_hash(target) != expected_hash:
            raise OSError("로컬 저장 SHA-256 검증에 실패했습니다")
        backup.unlink(missing_ok=True)
    except Exception:
        temporary.unlink(missing_ok=True)
        if installed_temporary:
            target.unlink(missing_ok=True)
        if moved_original and backup.exists():
            os.replace(backup, target)
        raise


def _recover_interrupted_replace(target: Path) -> None:
    backup = target.with_name(f"{target.name}.bak")
    if target.exists():
        backup.unlink(missing_ok=True)
    elif backup.exists():
        os.replace(backup, target)


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
