"""Research canonical OHLCV 검증."""

from __future__ import annotations

import math
import re
from datetime import timedelta

import polars as pl

CANONICAL_COLUMNS = (
    "timestamp",
    "open",
    "high",
    "low",
    "close",
    "volume",
)


def timeframe_duration(timeframe: str) -> timedelta:
    match = re.fullmatch(r"([1-9][0-9]*)([mhd])", timeframe)
    if match is None:
        raise ValueError(f"지원하지 않는 timeframe입니다: {timeframe}")
    value = int(match.group(1))
    unit = match.group(2)
    if unit == "m":
        return timedelta(minutes=value)
    if unit == "h":
        return timedelta(hours=value)
    return timedelta(days=value)


def validate_ohlcv_dataframe(
    df: pl.DataFrame,
    identifier: str,
    timeframe: str,
    *,
    require_exact_schema: bool = False,
) -> None:
    """정렬, 간격, null, 가격, OHLC 관계와 거래량을 검증한다."""
    if df.is_empty():
        raise ValueError(f"{identifier}: 빈 OHLCV 데이터입니다")

    missing = set(CANONICAL_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(
            f"{identifier}: 필수 컬럼이 없습니다: {sorted(missing)}"
        )
    if require_exact_schema and tuple(df.columns) != CANONICAL_COLUMNS:
        raise ValueError(
            f"{identifier}: canonical 컬럼 순서가 올바르지 않습니다"
        )

    null_counts = df.select(CANONICAL_COLUMNS).null_count().row(0)
    null_columns = [
        name
        for name, count in zip(CANONICAL_COLUMNS, null_counts)
        if count
    ]
    if null_columns:
        raise ValueError(
            f"{identifier}: null 값이 있습니다: {null_columns}"
        )

    timestamps = df.get_column("timestamp").to_list()
    if any(value is None for value in timestamps):
        raise ValueError(f"{identifier}: timestamp에 null 값이 있습니다")
    if timestamps != sorted(timestamps):
        raise ValueError(f"{identifier}: timestamp가 정렬되지 않았습니다")
    if len(set(timestamps)) != len(timestamps):
        raise ValueError(f"{identifier}: timestamp가 중복되었습니다")

    duration = timeframe_duration(timeframe)
    intraday = duration < timedelta(days=1)
    for previous, current in zip(timestamps, timestamps[1:]):
        if current <= previous:
            raise ValueError(
                f"{identifier}: timestamp가 증가하지 않습니다"
            )
        if (
            intraday
            and current.date() == previous.date()
            and current - previous != duration
        ):
            raise ValueError(
                f"{identifier}: 잘못된 intraday 간격입니다: "
                f"{previous} -> {current}"
            )

    for column in ("open", "high", "low", "close", "volume"):
        values = df.get_column(column).to_list()
        if any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            for value in values
        ):
            raise ValueError(
                f"{identifier}: {column}에 유한 숫자가 아닌 값이 있습니다"
            )

    invalid = df.filter(
        (pl.col("open") <= 0)
        | (pl.col("high") <= 0)
        | (pl.col("low") <= 0)
        | (pl.col("close") <= 0)
        | (pl.col("volume") < 0)
        | (pl.col("low") > pl.col("high"))
        | (pl.col("open") < pl.col("low"))
        | (pl.col("open") > pl.col("high"))
        | (pl.col("close") < pl.col("low"))
        | (pl.col("close") > pl.col("high"))
    )
    if not invalid.is_empty():
        raise ValueError(f"{identifier}: 잘못된 OHLCV 값이 있습니다")
