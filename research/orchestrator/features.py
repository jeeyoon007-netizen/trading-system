"""별도 feature Parquet과 데이터 품질 매니페스트 생성."""

from __future__ import annotations

import json
import os
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

import polars as pl

from orchestrator.market_data import SupplyFlow


def build_feature_dataset(
    *,
    business_date: date,
    raw_root: Path,
    canonical_root: Path,
    output_root: Path,
    stock_codes: list[str],
    kis_supply: dict[str, SupplyFlow],
    krx_supply: dict[str, SupplyFlow],
) -> tuple[Path, Path, dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    missing_krx: list[str] = []
    missing_kis: list[str] = []
    missing_input: list[str] = []
    max_supply_error = 0.0
    for code in stock_codes:
        raw_path = (
            raw_root
            / code
            / "1m"
            / f"{business_date.isoformat()}.parquet"
        )
        canonical_path = canonical_root / code / "15m.parquet"
        if not raw_path.is_file() or not canonical_path.is_file():
            missing_input.append(code)
            continue
        raw = pl.read_parquet(raw_path).sort("timestamp")
        canonical = pl.read_parquet(canonical_path).sort("timestamp")
        if raw.is_empty() or canonical.is_empty():
            missing_input.append(code)
            continue
        target_start = datetime.combine(business_date, datetime.min.time())
        previous = canonical.filter(pl.col("timestamp") < target_start)
        if previous.is_empty():
            missing_input.append(code)
            continue
        previous_close = float(previous.item(-1, "close"))
        opening = float(raw.item(0, "open"))
        first_five = raw.head(5)
        expected_five = float(raw.get_column("volume").mean() or 0.0) * 5
        volume_surge = (
            float(first_five.get_column("volume").sum()) / expected_five
            if expected_five > 0
            else 0.0
        )
        kis = kis_supply.get(code)
        if kis is None:
            missing_kis.append(code)
            kis = SupplyFlow(code, 0.0, 0.0)
        krx = krx_supply.get(code)
        if krx is None:
            missing_krx.append(code)
            krx = SupplyFlow(code, 0.0, 0.0)
        foreign_error = _relative_error(
            kis.foreign_net_buy,
            krx.foreign_net_buy,
        )
        institution_error = _relative_error(
            kis.institution_net_buy,
            krx.institution_net_buy,
        )
        supply_error = max(foreign_error, institution_error)
        max_supply_error = max(max_supply_error, supply_error)
        rows.append(
            {
                "date": business_date,
                "stock_code": code,
                "Gap_Pct": (opening / previous_close - 1.0) * 100.0,
                "vol_surge_ratio": volume_surge,
                "net_buy_foreign": kis.foreign_net_buy,
                "net_buy_inst": kis.institution_net_buy,
                "net_buy_personal": kis.personal_net_buy,
                "net_buy_securities": kis.securities_net_buy,
                "net_buy_investment_trust": kis.investment_trust_net_buy,
                "net_buy_private_fund": kis.private_fund_net_buy,
                "net_buy_bank": kis.bank_net_buy,
                "net_buy_insurance": kis.insurance_net_buy,
                "net_buy_merchant_bank": kis.merchant_bank_net_buy,
                "net_buy_pension_fund": kis.pension_fund_net_buy,
                "net_buy_other_corporation": (
                    kis.other_corporation_net_buy
                ),
                "net_buy_other_organization": (
                    kis.other_organization_net_buy
                ),
                "net_buy_qty_foreign": kis.foreign_net_buy_quantity,
                "net_buy_qty_inst": kis.institution_net_buy_quantity,
                "net_buy_qty_personal": kis.personal_net_buy_quantity,
                "krx_net_buy_foreign": krx.foreign_net_buy,
                "krx_net_buy_inst": krx.institution_net_buy,
                "supply_error_pct": supply_error * 100.0,
            }
        )
    missing_supply = sorted(set(missing_krx) | set(missing_kis))
    code_mismatch_rate = (
        len(missing_supply) / len(stock_codes) if stock_codes else 1.0
    )
    input_coverage_rate = (
        len(rows) / len(stock_codes) if stock_codes else 0.0
    )
    qa_pass = (
        input_coverage_rate == 1.0
        and code_mismatch_rate == 0
        and max_supply_error <= 0.005
    )
    output_root.mkdir(parents=True, exist_ok=True)
    feature_path = output_root / f"{business_date.isoformat()}.parquet"
    frame = (
        pl.DataFrame(rows)
        if rows
        else pl.DataFrame(
            schema={
                "date": pl.Date,
                "stock_code": pl.String,
                "Gap_Pct": pl.Float64,
                "vol_surge_ratio": pl.Float64,
                "net_buy_foreign": pl.Float64,
                "net_buy_inst": pl.Float64,
                "net_buy_personal": pl.Float64,
                "net_buy_securities": pl.Float64,
                "net_buy_investment_trust": pl.Float64,
                "net_buy_private_fund": pl.Float64,
                "net_buy_bank": pl.Float64,
                "net_buy_insurance": pl.Float64,
                "net_buy_merchant_bank": pl.Float64,
                "net_buy_pension_fund": pl.Float64,
                "net_buy_other_corporation": pl.Float64,
                "net_buy_other_organization": pl.Float64,
                "net_buy_qty_foreign": pl.Float64,
                "net_buy_qty_inst": pl.Float64,
                "net_buy_qty_personal": pl.Float64,
                "krx_net_buy_foreign": pl.Float64,
                "krx_net_buy_inst": pl.Float64,
                "supply_error_pct": pl.Float64,
            }
        )
    )
    temporary = feature_path.with_suffix(".tmp")
    frame.write_parquet(temporary, compression="zstd", statistics=True)
    _replace_file(temporary, feature_path)
    manifest = {
        "schema_version": "1.0.0",
        "business_date": business_date.isoformat(),
        "rows": len(rows),
        "input_coverage_rate": input_coverage_rate,
        "missing_input_symbols": missing_input,
        "code_mismatch_rate": code_mismatch_rate,
        "max_supply_error_rate": max_supply_error,
        "missing_krx_symbols": missing_krx,
        "missing_kis_symbols": missing_kis,
        "missing_supply_symbols": missing_supply,
        "qa_pass": qa_pass,
        "warning": None if qa_pass else "data_mismatch",
    }
    manifest_path = output_root / f"{business_date.isoformat()}.manifest.json"
    temporary_manifest = manifest_path.with_suffix(".tmp")
    temporary_manifest.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _replace_file(temporary_manifest, manifest_path)
    return feature_path, manifest_path, manifest


def _relative_error(left: float, right: float) -> float:
    return abs(left - right) / max(abs(right), 1.0)


def _replace_file(source: Path, target: Path) -> None:
    for attempt in range(5):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 4:
                target.write_bytes(source.read_bytes())
                try:
                    source.unlink(missing_ok=True)
                except PermissionError:
                    pass
                return
            time.sleep(0.05 * (attempt + 1))
