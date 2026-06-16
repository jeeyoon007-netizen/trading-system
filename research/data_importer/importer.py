"""CSV/Parquet historical data importer."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import polars as pl

from data_importer.config import ImportConfig
from data_importer.readers import source_reader
from data_importer.validation import (
    CANONICAL_COLUMNS,
    validate_ohlcv_dataframe,
)

RESEARCH_DIR = Path(__file__).resolve().parents[1]
PROTECTED_RAW_DIR = (RESEARCH_DIR / "data" / "raw").resolve()
PROTECTED_KIS_DIR = (RESEARCH_DIR / "data" / "kis").resolve()
FAILURE_SCHEMA_VERSION = "1.0.0"


@dataclass(frozen=True)
class ImportResult:
    parquet_path: Path
    manifest_path: Path
    sha256: str
    rows: int


def import_historical_data(config: ImportConfig) -> ImportResult:
    """외부 파일을 canonical Parquet과 manifest로 변환한다."""
    input_path = config.input_path.resolve()
    output_path = config.parquet_path.resolve()
    manifest_path = config.manifest_path.resolve()
    failure_path = config.failure_path.resolve()
    stage = "input"
    try:
        if not input_path.is_file():
            raise FileNotFoundError(
                f"입력 파일을 찾을 수 없습니다: {input_path}"
            )
        if output_path == input_path:
            raise ValueError("입력 파일과 출력 파일은 같을 수 없습니다")
        _assert_output_is_owned_by_importer(output_path)

        input_format = _resolve_input_format(config, input_path)
        stage = "source_read"
        try:
            source_df = source_reader(input_format).read(input_path, config)
        except Exception as exc:
            raise ValueError(
                f"입력 {input_format} 파일을 읽지 못했습니다"
            ) from exc

        stage = "mapping"
        canonical = _to_canonical(source_df, config)
        canonical = _apply_ordering_policy(canonical, config)
        stage = "validation"
        validate_ohlcv_dataframe(
            canonical,
            config.symbol,
            config.timeframe,
            require_exact_schema=True,
        )

        stage = "output_prepare"
        temporary_parquet = _temporary_path(output_path)
        temporary_manifest = _temporary_path(manifest_path)
        try:
            _write_parquet(canonical, temporary_parquet)
            written = pl.read_parquet(temporary_parquet)
            validate_ohlcv_dataframe(
                written,
                config.symbol,
                config.timeframe,
                require_exact_schema=True,
            )
            if not written.equals(canonical):
                raise ValueError("Parquet 재검증 결과가 변환 데이터와 다릅니다")
            data_hash = _file_hash(temporary_parquet)
            manifest = _build_manifest(
                config=config,
                input_path=input_path,
                input_format=input_format,
                canonical=canonical,
                output_path=output_path,
                data_hash=data_hash,
            )
            _write_json_file(temporary_manifest, manifest)
            stage = "output_commit"
            _replace_output_pair(
                temporary_parquet,
                output_path,
                temporary_manifest,
                manifest_path,
            )
        finally:
            temporary_parquet.unlink(missing_ok=True)
            temporary_manifest.unlink(missing_ok=True)
    except Exception as exc:
        _write_failure_report(
            failure_path=failure_path,
            config=config,
            input_path=input_path,
            stage=stage,
            error=exc,
        )
        raise

    failure_path.unlink(missing_ok=True)
    return ImportResult(
        parquet_path=output_path,
        manifest_path=manifest_path,
        sha256=data_hash,
        rows=len(canonical),
    )


def _resolve_input_format(config: ImportConfig, path: Path) -> str:
    if config.input_format != "auto":
        return config.input_format
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix in {".parquet", ".pq"}:
        return "parquet"
    raise ValueError(
        f"확장자로 입력 형식을 판별할 수 없습니다: {path.suffix}"
    )


def _to_canonical(
    source_df: pl.DataFrame,
    config: ImportConfig,
) -> pl.DataFrame:
    mapping = config.mapping.model_dump()
    missing = set(mapping.values()) - set(source_df.columns)
    if missing:
        raise ValueError(f"mapping 대상 컬럼이 없습니다: {sorted(missing)}")

    selected = source_df.select(
        [pl.col(source).alias(target) for target, source in mapping.items()]
    )
    timestamps = [
        _parse_timestamp(value, index, config)
        for index, value in enumerate(
            selected.get_column("timestamp").to_list(),
            start=1,
        )
    ]
    try:
        return selected.with_columns(
            pl.Series(
                "timestamp",
                timestamps,
                dtype=pl.Datetime("us"),
            ),
            *[
                pl.col(column).cast(pl.Float64, strict=True)
                for column in ("open", "high", "low", "close", "volume")
            ],
        ).select(CANONICAL_COLUMNS)
    except Exception as exc:
        raise ValueError(
            "가격 또는 거래량 컬럼을 숫자로 변환하지 못했습니다"
        ) from exc


def _parse_timestamp(
    value: Any,
    row_number: int,
    config: ImportConfig,
) -> datetime:
    if value is None:
        raise ValueError(f"{row_number}행 timestamp가 null입니다")
    try:
        parsed = _coerce_datetime(value, config)
        return _normalize_to_market_wall_clock(
            parsed,
            ZoneInfo(config.timezone),
        )
    except ValueError as exc:
        raise ValueError(
            f"{row_number}행 timestamp를 해석하지 못했습니다: {value!r}"
        ) from exc


def _coerce_datetime(value: Any, config: ImportConfig) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        unit = config.timestamp.unit
        if unit is None:
            raise ValueError("숫자 timestamp에는 unit 설정이 필요합니다")
        factors = {"s": 1, "ms": 1_000, "us": 1_000_000, "ns": 1_000_000_000}
        return datetime.fromtimestamp(value / factors[unit], tz=UTC)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp는 문자열, 숫자 또는 datetime이어야 합니다")

    text = value.strip()
    if config.timestamp.format:
        return datetime.strptime(text, config.timestamp.format)
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            "ISO 8601이 아닌 문자열에는 timestamp.format이 필요합니다"
        ) from exc


def _normalize_to_market_wall_clock(
    value: datetime,
    timezone: ZoneInfo,
) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(timezone).replace(tzinfo=None)

    fold_zero = value.replace(tzinfo=timezone, fold=0)
    fold_one = value.replace(tzinfo=timezone, fold=1)
    valid_zero = _round_trips(fold_zero, value, timezone)
    valid_one = _round_trips(fold_one, value, timezone)
    if not valid_zero and not valid_one:
        raise ValueError("존재하지 않는 현지 시각입니다")
    if (
        valid_zero
        and valid_one
        and fold_zero.utcoffset() != fold_one.utcoffset()
    ):
        raise ValueError("DST 중복 현지 시각은 명시적 offset이 필요합니다")
    return value


def _round_trips(
    aware: datetime,
    original: datetime,
    timezone: ZoneInfo,
) -> bool:
    return (
        aware.astimezone(UTC)
        .astimezone(timezone)
        .replace(tzinfo=None)
        == original
    )


def _apply_ordering_policy(
    canonical: pl.DataFrame,
    config: ImportConfig,
) -> pl.DataFrame:
    timestamps = canonical.get_column("timestamp").to_list()
    if len(set(timestamps)) != len(timestamps):
        raise ValueError(f"{config.symbol}: timestamp가 중복되었습니다")
    if timestamps == sorted(timestamps):
        return canonical
    if config.timestamp.ordering == "reject":
        raise ValueError(f"{config.symbol}: timestamp가 정렬되지 않았습니다")
    return canonical.sort("timestamp")


def _build_manifest(
    *,
    config: ImportConfig,
    input_path: Path,
    input_format: str,
    canonical: pl.DataFrame,
    output_path: Path,
    data_hash: str,
) -> dict[str, Any]:
    timestamps = canonical.get_column("timestamp").to_list()
    timezone = ZoneInfo(config.timezone)
    start = timestamps[0].replace(tzinfo=timezone).isoformat()
    end = timestamps[-1].replace(tzinfo=timezone).isoformat()
    config_payload = config.model_dump(mode="json")
    config_hash = hashlib.sha256(
        json.dumps(
            config_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    return {
        "schema_version": "1.0.0",
        "source": config.source,
        "market": config.market,
        "symbol": config.symbol,
        "timeframe": config.timeframe,
        "timezone": config.timezone,
        "adjustment": config.adjustment,
        "date_range": {"start": start, "end": end},
        "rows": len(canonical),
        "sha256": data_hash,
        "imported_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "input": {
            "path": str(input_path),
            "format": input_format,
            "sha256": _file_hash(input_path),
        },
        "output": {
            "path": str(output_path),
            "schema": list(CANONICAL_COLUMNS),
            "timestamp_semantics": "timezone-naive market wall clock",
        },
        "transformation": {
            "mapping": config.mapping.model_dump(),
            "timestamp_format": config.timestamp.format,
            "timestamp_unit": config.timestamp.unit,
            "ordering": config.timestamp.ordering,
            "config_sha256": config_hash,
        },
    }


def _temporary_path(target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
        delete=False,
    )
    handle.close()
    return Path(handle.name)


def _write_parquet(canonical: pl.DataFrame, path: Path) -> None:
    canonical.write_parquet(
        path,
        compression="zstd",
        statistics=True,
    )


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _config_hash(config: ImportConfig) -> str:
    payload = json.dumps(
        config.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _assert_output_is_owned_by_importer(output_path: Path) -> None:
    if _is_protected_output(output_path):
        raise ValueError(
            f"{output_path}은 importer로 덮어쓸 수 없습니다: 보호 경로입니다"
        )


def _is_protected_output(path: Path) -> bool:
    return any(
        path.is_relative_to(protected)
        for protected in (PROTECTED_RAW_DIR, PROTECTED_KIS_DIR)
    )


def _replace_output_pair(
    temporary_parquet: Path,
    output_path: Path,
    temporary_manifest: Path,
    manifest_path: Path,
) -> None:
    token = uuid4().hex
    parquet_backup = output_path.with_name(f".{output_path.name}.{token}.bak")
    manifest_backup = manifest_path.with_name(
        f".{manifest_path.name}.{token}.bak"
    )
    backups: list[tuple[Path, Path]] = []
    installed: list[Path] = []
    committed = False
    try:
        for target, backup in (
            (output_path, parquet_backup),
            (manifest_path, manifest_backup),
        ):
            if target.exists():
                os.replace(target, backup)
                backups.append((target, backup))
        os.replace(temporary_parquet, output_path)
        installed.append(output_path)
        os.replace(temporary_manifest, manifest_path)
        installed.append(manifest_path)
        committed = True
    except Exception:
        for target in reversed(installed):
            target.unlink(missing_ok=True)
        for target, backup in reversed(backups):
            if backup.exists():
                os.replace(backup, target)
        raise
    finally:
        if committed:
            for _, backup in backups:
                backup.unlink(missing_ok=True)


def _write_failure_report(
    *,
    failure_path: Path,
    config: ImportConfig,
    input_path: Path,
    stage: str,
    error: Exception,
) -> None:
    if _is_protected_output(failure_path):
        return
    try:
        input_hash = _file_hash(input_path) if input_path.is_file() else None
    except OSError:
        input_hash = None
    payload = {
        "schema_version": FAILURE_SCHEMA_VERSION,
        "source": config.source,
        "market": config.market,
        "symbol": config.symbol,
        "timeframe": config.timeframe,
        "input_path": str(input_path),
        "input_sha256": input_hash,
        "config_sha256": _config_hash(config),
        "failed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "stage": stage,
        "error_code": _error_code(error),
        "message": str(error),
    }
    try:
        _atomic_write_json(failure_path, payload)
    except OSError:
        # report 저장 오류가 원래 import 오류를 가리지 않게 한다.
        pass


def _error_code(error: Exception) -> str:
    if isinstance(error, FileNotFoundError):
        return "INPUT_NOT_FOUND"
    if isinstance(error, PermissionError):
        return "PERMISSION_DENIED"
    if isinstance(error, ValueError):
        return "DATA_VALIDATION_FAILED"
    return "IMPORT_FAILED"


def _write_json_file(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    json.loads(path.read_text(encoding="utf-8"))


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = _temporary_path(path)
    try:
        _write_json_file(temporary_path, payload)
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)
