"""Historical source file reader 계약."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

import polars as pl

from data_importer.config import ImportConfig


class HistoricalSourceReader(Protocol):
    """Importer가 지원하는 파일 reader의 최소 계약."""

    input_format: str

    def read(self, path: Path, config: ImportConfig) -> pl.DataFrame:
        """외부 파일을 원본 컬럼을 유지한 DataFrame으로 읽는다."""


class CsvSourceReader:
    input_format = "csv"

    def read(self, path: Path, config: ImportConfig) -> pl.DataFrame:
        return pl.read_csv(
            path,
            separator=config.csv.separator,
            infer_schema_length=None,
        )


class ParquetSourceReader:
    input_format = "parquet"

    def read(self, path: Path, config: ImportConfig) -> pl.DataFrame:
        return pl.read_parquet(path)


READERS: dict[str, HistoricalSourceReader] = {
    reader.input_format: reader
    for reader in (CsvSourceReader(), ParquetSourceReader())
}


def source_reader(input_format: str) -> HistoricalSourceReader:
    try:
        return READERS[input_format]
    except KeyError as exc:
        raise ValueError(f"지원하지 않는 입력 형식입니다: {input_format}") from exc
