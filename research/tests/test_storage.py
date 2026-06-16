from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from uuid import uuid4

import polars as pl
import pytest

from storage import (
    LocalArtifactStore,
    LocalDatasetStore,
    artifact_key,
    canonical_dataset_key,
    raw_dataset_key,
    validate_storage_key,
)
from storage import stores as stores_module


@pytest.fixture
def storage_tmp_path():
    path = Path("tests") / "_storage_tmp" / str(uuid4())
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _frame(close: float = 101.0) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "timestamp": [1_717_718_400_000],
            "open": [100.0],
            "high": [102.0],
            "low": [99.0],
            "close": [close],
            "volume": [1000],
        }
    )


def test_local_dataset_store_read_write_and_hash(storage_tmp_path: Path):
    store = LocalDatasetStore(storage_tmp_path)
    key = canonical_dataset_key("005930", "15m")
    expected_hash = store.write_frame(key, _frame())

    assert store.read_frame(key).equals(_frame())
    assert store.sha256(key) == expected_hash
    assert store.size(key) > 0


def test_local_artifact_store_preserves_original_on_replace_failure(
    storage_tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    store = LocalArtifactStore(storage_tmp_path)
    key = "current.json"
    original_hash = store.write_json(key, {"run_id": "original"})

    def fail_replace(source: Path, target: Path) -> None:
        raise OSError("교체 실패")

    monkeypatch.setattr(stores_module.os, "replace", fail_replace)

    with pytest.raises(OSError, match="교체 실패"):
        store.write_json(key, {"run_id": "new"})

    assert store.read_json(key) == {"run_id": "original"}
    assert store.sha256(key) == original_hash


@pytest.mark.parametrize(
    "key",
    [
        "../outside.parquet",
        "datasets/canonical/../outside.parquet",
        "/absolute/path.parquet",
        r"datasets\canonical\005930\15m.parquet",
        "datasets//canonical/005930/15m.parquet",
    ],
)
def test_local_store_blocks_key_traversal(
    storage_tmp_path: Path,
    key: str,
):
    store = LocalDatasetStore(storage_tmp_path)

    with pytest.raises(ValueError, match="storage key"):
        store.exists(key)


def test_python_storage_keys_match_shared_fixture():
    fixture_path = Path(__file__).resolve().parents[2] / "storage_key_fixtures.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))

    builders = {
        "raw": raw_dataset_key,
        "canonical": canonical_dataset_key,
        "artifact": artifact_key,
    }
    for item in fixture["valid"]:
        assert builders[item["kind"]](*item["args"]) == item["key"]
        assert validate_storage_key(item["key"]) == item["key"]
    for key in fixture["invalid"]:
        with pytest.raises(ValueError):
            validate_storage_key(key)


def test_artifact_hash_is_file_bytes_hash(storage_tmp_path: Path):
    store = LocalArtifactStore(storage_tmp_path)
    key = "runs/run-1/manifest.json"
    digest = store.write_json(key, {"status": "success"})
    file_path = (
        storage_tmp_path / "runs" / "run-1" / "manifest.json"
    )

    assert digest == hashlib.sha256(file_path.read_bytes()).hexdigest()
