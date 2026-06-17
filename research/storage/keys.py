"""Python과 TypeScript가 공유하는 논리 저장 key 규칙."""

from __future__ import annotations

import re

_SEGMENT_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_TIMEFRAME_PATTERN = re.compile(r"^[1-9][0-9]*[mhd]$")
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_storage_key(key: str) -> str:
    """상대 POSIX key만 허용하고 traversal과 모호한 구분자를 차단한다."""
    if not key or key.startswith("/") or "\\" in key:
        raise ValueError(f"잘못된 storage key입니다: {key!r}")
    segments = key.split("/")
    if any(
        segment in {"", ".", ".."} or not _SEGMENT_PATTERN.fullmatch(segment)
        for segment in segments
    ):
        raise ValueError(f"잘못된 storage key입니다: {key!r}")
    return key


def raw_dataset_key(
    source: str,
    symbol: str,
    timeframe: str,
    date: str,
) -> str:
    _validate_timeframe(timeframe)
    if not _DATE_PATTERN.fullmatch(date):
        raise ValueError(f"잘못된 dataset 날짜입니다: {date!r}")
    return validate_storage_key(
        f"datasets/raw/{source}/{symbol}/{timeframe}/{date}.parquet"
    )


def canonical_dataset_key(symbol: str, timeframe: str) -> str:
    _validate_timeframe(timeframe)
    return validate_storage_key(
        f"datasets/canonical/{symbol}/{timeframe}.parquet"
    )


def artifact_key(run_id: str, name: str) -> str:
    return validate_storage_key(f"artifacts/research/runs/{run_id}/{name}")


def _validate_timeframe(timeframe: str) -> None:
    if not _TIMEFRAME_PATTERN.fullmatch(timeframe):
        raise ValueError(f"잘못된 timeframe입니다: {timeframe!r}")
