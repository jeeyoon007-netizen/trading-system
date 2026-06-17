from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import polars as pl
import pytest

import data_importer.importer as importer_module
from data_importer import (
    CsvSourceReader,
    ImportConfig,
    ParquetSourceReader,
    import_historical_data,
)
from data_importer.cli import main as importer_main
from pipeline import step_1_load_data
from schemas import ResearchConfig

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "data_importer"
SAMPLE_CSV = FIXTURE_DIR / "sample_vendor.csv"


@pytest.fixture
def importer_tmp_path():
    path = Path("tests") / "_data_importer_tmp" / str(uuid4())
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _config(
    input_path: Path,
    output_dir: Path,
    **overrides,
) -> ImportConfig:
    payload = {
        "input_path": input_path,
        "output_dir": output_dir,
        "input_format": "auto",
        "mapping": {
            "timestamp": "vendor_time",
            "open": "o",
            "high": "h",
            "low": "l",
            "close": "c",
            "volume": "qty",
        },
        "symbol": "TEST",
        "market": "TEST_MARKET",
        "timeframe": "15m",
        "timezone": "Asia/Seoul",
        "source": "TEST_FIXTURE",
        "adjustment": "none",
    }
    payload.update(overrides)
    return ImportConfig(**payload)


def _write_csv(path: Path, rows: list[str]) -> None:
    path.write_text(
        "vendor_time,o,h,l,c,qty\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_imports_valid_csv_and_writes_manifest(importer_tmp_path):
    config = _config(SAMPLE_CSV, importer_tmp_path)

    result = import_historical_data(config)

    frame = pl.read_parquet(result.parquet_path)
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert frame.columns == [
        "timestamp",
        "open",
        "high",
        "low",
        "close",
        "volume",
    ]
    assert frame.get_column("timestamp").to_list() == [
        datetime(2025, 1, 2, 9, 0),
        datetime(2025, 1, 2, 9, 15),
        datetime(2025, 1, 2, 9, 30),
    ]
    assert manifest["source"] == "TEST_FIXTURE"
    assert manifest["market"] == "TEST_MARKET"
    assert manifest["symbol"] == "TEST"
    assert manifest["timeframe"] == "15m"
    assert manifest["timezone"] == "Asia/Seoul"
    assert manifest["adjustment"] == "none"
    assert manifest["rows"] == 3
    assert manifest["sha256"] == _sha256(result.parquet_path)
    assert manifest["date_range"] == {
        "start": "2025-01-02T09:00:00+09:00",
        "end": "2025-01-02T09:30:00+09:00",
    }
    assert manifest["imported_at"].endswith("Z")


def test_imports_valid_parquet(importer_tmp_path):
    input_path = importer_tmp_path / "vendor.parquet"
    pl.DataFrame(
        {
            "ts": [
                datetime(2025, 1, 2, 9),
                datetime(2025, 1, 2, 9, 15),
            ],
            "op": [100, 101],
            "hi": [102, 103],
            "lo": [99, 100],
            "cl": [101, 102],
            "vol": [1000, 1200],
        }
    ).write_parquet(input_path)
    config = _config(
        input_path,
        importer_tmp_path / "output",
        mapping={
            "timestamp": "ts",
            "open": "op",
            "high": "hi",
            "low": "lo",
            "close": "cl",
            "volume": "vol",
        },
    )

    result = import_historical_data(config)

    assert result.rows == 2
    assert pl.read_parquet(result.parquet_path).schema == {
        "timestamp": pl.Datetime("us"),
        "open": pl.Float64,
        "high": pl.Float64,
        "low": pl.Float64,
        "close": pl.Float64,
        "volume": pl.Float64,
    }


def test_source_readers_implement_shared_contract(importer_tmp_path):
    csv_config = _config(SAMPLE_CSV, importer_tmp_path)
    csv_frame = CsvSourceReader().read(SAMPLE_CSV, csv_config)
    parquet_path = importer_tmp_path / "source.parquet"
    csv_frame.write_parquet(parquet_path)

    assert CsvSourceReader.input_format == "csv"
    assert ParquetSourceReader.input_format == "parquet"
    assert ParquetSourceReader().read(parquet_path, csv_config).equals(
        csv_frame
    )


def test_reverse_timestamps_are_sorted_or_rejected_by_policy(
    importer_tmp_path,
):
    input_path = importer_tmp_path / "reverse.csv"
    _write_csv(
        input_path,
        [
            "2025-01-02T09:15:00,101,103,100,102,1200",
            "2025-01-02T09:00:00,100,102,99,101,1000",
        ],
    )

    sorted_result = import_historical_data(
        _config(input_path, importer_tmp_path / "sorted")
    )
    timestamps = pl.read_parquet(
        sorted_result.parquet_path
    ).get_column("timestamp").to_list()
    assert timestamps == sorted(timestamps)

    with pytest.raises(ValueError, match="정렬되지"):
        import_historical_data(
            _config(
                input_path,
                importer_tmp_path / "rejected",
                timestamp={"ordering": "reject"},
            )
        )


def test_duplicate_timestamp_is_rejected(importer_tmp_path):
    input_path = importer_tmp_path / "duplicate.csv"
    _write_csv(
        input_path,
        [
            "2025-01-02T09:00:00,100,102,99,101,1000",
            "2025-01-02T09:00:00,101,103,100,102,1200",
        ],
    )

    with pytest.raises(ValueError, match="중복"):
        import_historical_data(
            _config(input_path, importer_tmp_path / "output")
        )


def test_null_is_rejected(importer_tmp_path):
    input_path = importer_tmp_path / "null.csv"
    _write_csv(
        input_path,
        [
            "2025-01-02T09:00:00,100,102,99,101,1000",
            "2025-01-02T09:15:00,101,,100,102,1200",
        ],
    )

    with pytest.raises(ValueError, match="null"):
        import_historical_data(
            _config(input_path, importer_tmp_path / "output")
        )


def test_invalid_ohlc_is_rejected(importer_tmp_path):
    input_path = importer_tmp_path / "ohlc.csv"
    _write_csv(
        input_path,
        [
            "2025-01-02T09:00:00,100,102,99,101,1000",
            "2025-01-02T09:15:00,104,103,100,102,1200",
        ],
    )

    with pytest.raises(ValueError, match="잘못된 OHLCV"):
        import_historical_data(
            _config(input_path, importer_tmp_path / "output")
        )
    failure = json.loads(
        (
            importer_tmp_path
            / "output"
            / "TEST"
            / "15m.failure.json"
        ).read_text(encoding="utf-8")
    )
    assert failure["stage"] == "validation"
    assert failure["error_code"] == "DATA_VALIDATION_FAILED"
    assert failure["input_sha256"] == _sha256(input_path)


@pytest.mark.parametrize(
    "invalid_row",
    [
        "2025-01-02T09:15:00,0,103,100,102,1200",
        "2025-01-02T09:15:00,101,103,100,102,-1",
    ],
)
def test_nonpositive_price_or_negative_volume_is_rejected(
    importer_tmp_path,
    invalid_row,
):
    input_path = importer_tmp_path / "invalid_value.csv"
    _write_csv(
        input_path,
        [
            "2025-01-02T09:00:00,100,102,99,101,1000",
            invalid_row,
        ],
    )

    with pytest.raises(ValueError, match="잘못된 OHLCV"):
        import_historical_data(
            _config(input_path, importer_tmp_path / "output")
        )


def test_invalid_intraday_interval_is_rejected(importer_tmp_path):
    input_path = importer_tmp_path / "interval.csv"
    _write_csv(
        input_path,
        [
            "2025-01-02T09:00:00,100,102,99,101,1000",
            "2025-01-02T09:30:00,101,103,100,102,1200",
        ],
    )

    with pytest.raises(ValueError, match="intraday"):
        import_historical_data(
            _config(input_path, importer_tmp_path / "output")
        )


def test_missing_mapping_column_is_rejected(importer_tmp_path):
    config = _config(
        SAMPLE_CSV,
        importer_tmp_path,
        mapping={
            "timestamp": "missing_timestamp",
            "open": "o",
            "high": "h",
            "low": "l",
            "close": "c",
            "volume": "qty",
        },
    )

    with pytest.raises(ValueError, match="mapping 대상 컬럼"):
        import_historical_data(config)
    failure = json.loads(config.failure_path.read_text(encoding="utf-8"))
    assert failure["stage"] == "mapping"


def test_same_input_and_config_produce_same_data_hash(importer_tmp_path):
    config = _config(SAMPLE_CSV, importer_tmp_path)

    first = import_historical_data(config)
    first_bytes = first.parquet_path.read_bytes()
    second = import_historical_data(config)

    assert first.sha256 == second.sha256
    assert first_bytes == second.parquet_path.read_bytes()


def test_failed_reimport_preserves_previous_output(importer_tmp_path):
    output_dir = importer_tmp_path / "output"
    valid_result = import_historical_data(_config(SAMPLE_CSV, output_dir))
    parquet_before = valid_result.parquet_path.read_bytes()
    manifest_before = valid_result.manifest_path.read_bytes()
    invalid_path = importer_tmp_path / "invalid.csv"
    _write_csv(
        invalid_path,
        [
            "2025-01-02T09:00:00,100,102,99,101,1000",
            "2025-01-02T09:15:00,104,103,100,102,1200",
        ],
    )

    with pytest.raises(ValueError):
        import_historical_data(_config(invalid_path, output_dir))

    assert valid_result.parquet_path.read_bytes() == parquet_before
    assert valid_result.manifest_path.read_bytes() == manifest_before


def test_missing_input_writes_safe_failure_report(importer_tmp_path):
    config = _config(
        importer_tmp_path / "missing.csv",
        importer_tmp_path / "output",
    )

    with pytest.raises(FileNotFoundError):
        import_historical_data(config)

    failure = json.loads(config.failure_path.read_text(encoding="utf-8"))
    assert failure["stage"] == "input"
    assert failure["input_sha256"] is None
    assert failure["error_code"] == "INPUT_NOT_FOUND"


def test_unreadable_source_writes_failure_report(importer_tmp_path):
    input_path = importer_tmp_path / "broken.parquet"
    input_path.write_bytes(b"not-a-parquet-file")
    config = _config(input_path, importer_tmp_path / "output")

    with pytest.raises(ValueError, match="읽지 못했습니다"):
        import_historical_data(config)

    failure = json.loads(config.failure_path.read_text(encoding="utf-8"))
    assert failure["stage"] == "source_read"
    assert failure["input_sha256"] == _sha256(input_path)


def test_parquet_temporary_write_failure_preserves_previous_pair(
    importer_tmp_path,
    monkeypatch,
):
    output_dir = importer_tmp_path / "output"
    result = import_historical_data(_config(SAMPLE_CSV, output_dir))
    parquet_before = result.parquet_path.read_bytes()
    manifest_before = result.manifest_path.read_bytes()

    def fail_write(_canonical, _path):
        raise OSError("Parquet 임시 쓰기 실패")

    monkeypatch.setattr(importer_module, "_write_parquet", fail_write)

    with pytest.raises(OSError, match="Parquet 임시 쓰기 실패"):
        import_historical_data(_config(SAMPLE_CSV, output_dir))

    assert result.parquet_path.read_bytes() == parquet_before
    assert result.manifest_path.read_bytes() == manifest_before


def test_successful_reimport_removes_stale_failure_report(importer_tmp_path):
    output_dir = importer_tmp_path / "output"
    invalid = importer_tmp_path / "invalid.csv"
    _write_csv(
        invalid,
        ["2025-01-02T09:00:00,100,99,98,101,1000"],
    )
    config = _config(invalid, output_dir)
    with pytest.raises(ValueError):
        import_historical_data(config)
    assert config.failure_path.exists()

    import_historical_data(_config(SAMPLE_CSV, output_dir))

    assert not config.failure_path.exists()


def test_manifest_commit_failure_restores_previous_output_pair(
    importer_tmp_path,
    monkeypatch,
):
    output_dir = importer_tmp_path / "output"
    result = import_historical_data(_config(SAMPLE_CSV, output_dir))
    parquet_before = result.parquet_path.read_bytes()
    manifest_before = result.manifest_path.read_bytes()
    real_replace = importer_module.os.replace

    def fail_new_manifest(source, target):
        source_path = Path(source)
        target_path = Path(target)
        if (
            target_path == result.manifest_path
            and source_path.suffix == ".tmp"
        ):
            raise OSError("manifest 교체 실패")
        real_replace(source, target)

    monkeypatch.setattr(importer_module.os, "replace", fail_new_manifest)

    with pytest.raises(OSError, match="manifest 교체 실패"):
        import_historical_data(_config(SAMPLE_CSV, output_dir))

    assert result.parquet_path.read_bytes() == parquet_before
    assert result.manifest_path.read_bytes() == manifest_before


@pytest.mark.parametrize("protected_name", ["raw", "kis"])
def test_importer_rejects_harvester_owned_paths(protected_name):
    config = _config(SAMPLE_CSV, Path("data") / protected_name)

    with pytest.raises(ValueError, match="덮어쓸 수 없습니다"):
        import_historical_data(config)
    assert not config.parquet_path.exists()
    assert not config.manifest_path.exists()
    assert not config.failure_path.exists()


def test_fixture_output_is_read_by_step_1_load_data(importer_tmp_path):
    result = import_historical_data(
        _config(SAMPLE_CSV, importer_tmp_path)
    )
    research_config = ResearchConfig(
        target_stocks=["TEST"],
        timeframe="15m",
        data_dir=str(result.parquet_path.parent.parent),
        market_analysis={
            "sector_map": {"TEST": "test"},
            "kospi_proxy_codes": ["TEST"],
        },
        wfo={
            "parameter_grid": [
                {
                    "stop_loss_atr_multiplier": 2.0,
                    "take_profit_atr_multiplier": 3.0,
                }
            ]
        },
    )

    loaded = step_1_load_data(research_config)

    assert loaded["TEST"].height == 3
    assert loaded["TEST"].columns == [
        "timestamp",
        "open",
        "high",
        "low",
        "close",
        "volume",
    ]


def test_cli_returns_nonzero_for_invalid_input(importer_tmp_path):
    config_path = importer_tmp_path / "invalid.json"
    config_path.write_text(
        json.dumps(
            {
                **_config(
                    SAMPLE_CSV,
                    importer_tmp_path,
                ).model_dump(mode="json"),
                "input_path": "missing.csv",
            }
        ),
        encoding="utf-8",
    )

    assert importer_main(["--config", str(config_path)]) == 1
