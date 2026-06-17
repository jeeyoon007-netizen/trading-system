"""실제 historical Research 검증 gate와 보고서 구성."""

from __future__ import annotations

import calendar
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from monte_carlo_score import calculate_monte_carlo_score
from validation.metrics import backtest_metrics, degradation
from validation.montecarlo import MonteCarloEngine
from validation.perturbations import (
    DEFAULT_COMMISSION_RATES,
    ENTRY_DELAYS,
    SLIPPAGE_LEVELS,
    config_with_commission,
    config_with_slippage,
    delay_patterns,
)


def build_dataset_lineage(
    *,
    research_root: Path,
    config: Any,
    entries: list[dict[str, Any]],
    aggregate_sha256: str,
    stock_dfs: dict[str, pl.DataFrame],
) -> dict[str, Any]:
    """설정, upstream manifest, 실제 파일에서 데이터 계보를 정규화한다."""
    upstream: dict[str, Any] | None = None
    upstream_hash: str | None = None
    if config.data_source.manifest_path:
        manifest_path = (
            research_root / config.data_source.manifest_path
        ).resolve()
        if not manifest_path.is_file():
            raise FileNotFoundError(
                f"dataset manifest를 찾을 수 없습니다: {manifest_path}"
            )
        upstream = json.loads(manifest_path.read_text(encoding="utf-8"))
        upstream_hash = _file_hash(manifest_path)

    timestamps = [
        timestamp
        for frame in stock_dfs.values()
        for timestamp in (
            frame.get_column("timestamp").min(),
            frame.get_column("timestamp").max(),
        )
        if timestamp is not None
    ]
    return {
        "source": config.data_source.source,
        "adjustment": config.data_source.adjustment,
        "date_range": {
            "start": min(timestamps).isoformat() if timestamps else None,
            "end": max(timestamps).isoformat() if timestamps else None,
        },
        "sha256": aggregate_sha256,
        "files": entries,
        "upstream_manifest": {
            "path": config.data_source.manifest_path,
            "sha256": upstream_hash,
            "schema_version": (
                upstream.get("schema_version")
                if isinstance(upstream, dict)
                else None
            ),
        },
    }


def evaluate_preflight(
    config: Any,
    lineage: dict[str, Any],
) -> dict[str, Any]:
    """WFO를 만들 수 없는 기간은 성능 0이 아닌 미실행으로 판정한다."""
    reasons: list[str] = []
    date_range = lineage["date_range"]
    start = _parse_datetime(date_range.get("start"))
    end = _parse_datetime(date_range.get("end"))
    possible_windows = (
        _possible_wfo_windows(start, end, config)
        if start is not None and end is not None
        else 0
    )
    if possible_windows < config.wfo.min_oos_windows:
        reasons.append("period_insufficient")
    return {
        "ready": not reasons,
        "status": "ready" if not reasons else "not_run",
        "possible_oos_windows": possible_windows,
        "required_oos_windows": config.wfo.min_oos_windows,
        "reasons": reasons,
    }


def run_robustness_validation(
    *,
    pipeline_module: Any,
    config: Any,
    stock_dfs: dict[str, Any],
    patterns: dict[str, dict[int, list[Any]]],
    market: dict[int, Any],
    baseline_result: Any,
) -> dict[str, Any]:
    """Monte Carlo, 비용, slippage, 진입 지연 결과를 한 요약으로 묶는다."""
    baseline = backtest_metrics(baseline_result)
    monte_carlo = MonteCarloEngine(
        simulations=config.validation_gate.monte_carlo_simulations,
        seed=0,
    ).run(
        baseline_result.trades,
        initial_capital=float(baseline_result.initial_capital),
    )
    slippage = _stress_runs(
        pipeline_module=pipeline_module,
        config=config,
        stock_dfs=stock_dfs,
        patterns=patterns,
        market=market,
        baseline_result=baseline_result,
        baseline=baseline,
        values=SLIPPAGE_LEVELS,
        kind="slippage",
    )
    commission = _stress_runs(
        pipeline_module=pipeline_module,
        config=config,
        stock_dfs=stock_dfs,
        patterns=patterns,
        market=market,
        baseline_result=baseline_result,
        baseline=baseline,
        values=DEFAULT_COMMISSION_RATES,
        kind="commission",
    )
    lengths = {code: len(frame) for code, frame in stock_dfs.items()}
    entry_delay: list[dict[str, Any]] = []
    for bars in ENTRY_DELAYS:
        result = pipeline_module.run_portfolio_backtest(
            stock_dfs,
            delay_patterns(patterns, bars, lengths),
            market,
            config,
        )
        metrics = backtest_metrics(result)
        entry_delay.append(
            {
                "entry_delay_bars": bars,
                "metrics": metrics,
                "degradation": degradation(baseline, metrics),
            }
        )
    score, components = calculate_monte_carlo_score(
        monte_carlo=monte_carlo,
        slippage=slippage,
        entry_delay=entry_delay,
    )
    return {
        "pass": score >= config.validation_gate.min_monte_carlo_score,
        "score": score,
        "minimum_score": config.validation_gate.min_monte_carlo_score,
        "score_components": components,
        "monte_carlo": monte_carlo,
        "baseline": baseline,
        "slippage_stress": slippage,
        "commission_stress": commission,
        "entry_delay_stress": entry_delay,
    }


def build_gate_summary(
    *,
    config: Any,
    lineage: dict[str, Any],
    preflight: dict[str, Any],
    wfo_summary: Any | None,
    result: Any | None,
    robustness: dict[str, Any] | None,
) -> dict[str, Any]:
    """실행 profile과 모든 검증 결과를 최종 Research gate로 결합한다."""
    reasons = list(preflight["reasons"])
    if config.execution_profile == "simulation":
        reasons.append("simulation_profile")
    if (
        config.execution_profile == "historical_real"
        and config.market_analysis.data_mode == "simulation"
    ):
        reasons.append("simulated_market_analysis")
    if lineage["source"].upper().startswith("SYNTHETIC"):
        reasons.append("synthetic_source")

    if wfo_summary is not None:
        if wfo_summary.valid_windows < config.wfo.min_oos_windows:
            reasons.append("oos_windows_insufficient")
        if any(
            window.status == "insufficient_data"
            for window in wfo_summary.windows
        ):
            reasons.append("trades_per_window_insufficient")
        if not wfo_summary.research_gate_passed:
            reasons.append("wfo_gate_failed")
    if robustness is not None and not robustness["pass"]:
        reasons.append("validation_failed")

    reasons = list(dict.fromkeys(reasons))
    gate_passed = (
        config.execution_profile == "historical_real"
        and preflight["ready"]
        and wfo_summary is not None
        and result is not None
        and robustness is not None
        and not reasons
    )
    status = (
        "not_run"
        if not preflight["ready"]
        else ("passed" if gate_passed else "failed")
    )
    return {
        "schema_version": "1.0.0",
        "execution_profile": config.execution_profile,
        "validation_status": status,
        "research_gate_passed": gate_passed,
        "next_stage_allowed": gate_passed,
        "gate_reasons": reasons,
        "data": {
            "source": lineage["source"],
            "adjustment": lineage["adjustment"],
            "date_range": lineage["date_range"],
            "sha256": lineage["sha256"],
            "symbols": list(config.target_stocks),
        },
        "sample": {
            "possible_oos_windows": preflight["possible_oos_windows"],
            "required_oos_windows": preflight["required_oos_windows"],
            "wfo_windows": (
                len(wfo_summary.windows) if wfo_summary is not None else 0
            ),
            "valid_oos_windows": (
                wfo_summary.valid_windows if wfo_summary is not None else 0
            ),
            "oos_trades": (
                wfo_summary.total_oos_trades if wfo_summary is not None else 0
            ),
            "min_trades_per_window": config.wfo.min_trades_per_window,
        },
        "performance": {
            "trades": len(result.trades) if result is not None else 0,
            "sharpe": (
                float(result.sharpe_ratio) if result is not None else None
            ),
            "mdd": (
                float(result.max_drawdown) if result is not None else None
            ),
            "profit_factor": (
                float(wfo_summary.avg_profit_factor)
                if wfo_summary is not None
                else None
            ),
        },
        "robustness": robustness,
    }


def _stress_runs(
    *,
    pipeline_module: Any,
    config: Any,
    stock_dfs: dict[str, Any],
    patterns: dict[str, dict[int, list[Any]]],
    market: dict[int, Any],
    baseline_result: Any,
    baseline: dict[str, float | int],
    values: tuple[float, ...],
    kind: str,
) -> list[dict[str, Any]]:
    scenarios: list[dict[str, Any]] = []
    baseline_value = (
        float(config.backtest.slippage_bps) / 10_000.0
        if kind == "slippage"
        else float(config.backtest.commission_rate)
    )
    for value in sorted(set((*values, baseline_value))):
        if value == baseline_value:
            result = baseline_result
        else:
            stressed = (
                config_with_slippage(config, value)
                if kind == "slippage"
                else config_with_commission(config, value)
            )
            result = pipeline_module.run_portfolio_backtest(
                stock_dfs,
                patterns,
                market,
                stressed,
            )
        metrics = backtest_metrics(result)
        scenarios.append(
            {
                f"{kind}_rate": value,
                "metrics": metrics,
                "degradation": degradation(baseline, metrics),
            }
        )
    return scenarios


def _possible_wfo_windows(
    start: datetime,
    end: datetime,
    config: Any,
) -> int:
    count = 0
    current = start
    while _advance_wfo(
        _advance_wfo(current, config, in_sample=True),
        config,
        in_sample=False,
    ) <= end:
        count += 1
        current = _advance_wfo(current, config, in_sample=False)
    return count


def _add_months(value: datetime, months: int) -> datetime:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _advance_wfo(
    value: datetime,
    config: Any,
    *,
    in_sample: bool,
) -> datetime:
    days = (
        config.wfo.in_sample_days
        if in_sample
        else config.wfo.out_of_sample_days
    )
    if days is not None:
        return value + timedelta(days=days)
    months = (
        config.wfo.in_sample_months
        if in_sample
        else config.wfo.out_of_sample_months
    )
    return _add_months(value, months)


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
