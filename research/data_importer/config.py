"""Historical data importer 설정 모델."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictBaseModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ColumnMapping(StrictBaseModel):
    timestamp: str = Field(min_length=1)
    open: str = Field(min_length=1)
    high: str = Field(min_length=1)
    low: str = Field(min_length=1)
    close: str = Field(min_length=1)
    volume: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_unique_columns(self) -> ColumnMapping:
        values = list(self.model_dump().values())
        if len(values) != len(set(values)):
            raise ValueError("mapping 컬럼명은 서로 달라야 합니다")
        return self


class TimestampPolicy(StrictBaseModel):
    format: str | None = None
    unit: Literal["s", "ms", "us", "ns"] | None = None
    ordering: Literal["sort", "reject"] = "sort"


class CsvOptions(StrictBaseModel):
    separator: str = Field(default=",", min_length=1, max_length=1)


class ImportConfig(StrictBaseModel):
    input_path: Path
    output_dir: Path = Path("data/imported")
    input_format: Literal["auto", "csv", "parquet"] = "auto"
    mapping: ColumnMapping
    symbol: str = Field(min_length=1)
    market: str = Field(min_length=1)
    timeframe: str = Field(pattern=r"^[1-9][0-9]*[mhd]$")
    timezone: str = Field(min_length=1)
    source: str = Field(min_length=1)
    adjustment: str = Field(min_length=1)
    timestamp: TimestampPolicy = Field(default_factory=TimestampPolicy)
    csv: CsvOptions = Field(default_factory=CsvOptions)

    @model_validator(mode="after")
    def validate_contract(self) -> ImportConfig:
        if re.search(r"[\\/]", self.symbol) or self.symbol in {".", ".."}:
            raise ValueError("symbol에는 경로 구분자를 사용할 수 없습니다")
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(
                f"알 수 없는 timezone입니다: {self.timezone}"
            ) from exc
        return self

    @classmethod
    def from_file(cls, path: str | Path) -> ImportConfig:
        config_path = Path(path).resolve()
        if not config_path.is_file():
            raise FileNotFoundError(
                f"import 설정 파일을 찾을 수 없습니다: {config_path}"
            )
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        config = cls(**payload)
        base_dir = config_path.parent
        if not config.input_path.is_absolute():
            config.input_path = (base_dir / config.input_path).resolve()
        if not config.output_dir.is_absolute():
            config.output_dir = (base_dir / config.output_dir).resolve()
        return config

    @property
    def parquet_path(self) -> Path:
        return self.output_dir / self.symbol / f"{self.timeframe}.parquet"

    @property
    def manifest_path(self) -> Path:
        return (
            self.output_dir
            / self.symbol
            / f"{self.timeframe}.manifest.json"
        )

    @property
    def failure_path(self) -> Path:
        return (
            self.output_dir
            / self.symbol
            / f"{self.timeframe}.failure.json"
        )
