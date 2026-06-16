"""Historical data importer CLI."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pydantic import ValidationError

from data_importer.config import ImportConfig
from data_importer.importer import import_historical_data


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="외부 OHLCV CSV/Parquet을 Research canonical Parquet으로 변환"
    )
    parser.add_argument(
        "--config",
        required=True,
        type=Path,
        help="JSON import 설정 파일 경로",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = ImportConfig.from_file(args.config)
        result = import_historical_data(config)
    except (OSError, ValueError, ValidationError) as exc:
        print(f"import 실패: {exc}", file=sys.stderr)
        return 1

    print(f"Parquet: {result.parquet_path}")
    print(f"Manifest: {result.manifest_path}")
    print(f"Rows: {result.rows}")
    print(f"SHA256: {result.sha256}")
    return 0
