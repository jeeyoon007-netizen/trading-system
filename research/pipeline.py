"""StockPulse research pipeline with fail-fast validation and run manifests."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sys
import tomllib
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl

from data_importer.validation import (
    validate_ohlcv_dataframe as validate_canonical_ohlcv_dataframe,
)
from schemas import (
    ChartPatternResult,
    MarketAnalysisResult,
    PortfolioBacktestResult,
    ResearchConfig,
    StrategyConfig,
    StrategyEntryRules,
    StrategyExitRules,
    StrategyFailureSummary,
    StrategyPositionSizing,
    StrategyVetoRules,
    StrategyWFOSummary,
)
from core.backtest import run_portfolio_backtest, walk_forward_optimization
from core.indicators import compute_all_indicators
from engines.chart_pattern_engine import ChartPatternEngine
from engines.failure_analysis_engine import FailureAnalysisEngine
from engines.market_analysis_engine import MarketAnalysisEngine
from validation.research_gate import (
    build_dataset_lineage,
    build_gate_summary,
    evaluate_preflight,
    run_robustness_validation,
)
from storage import (
    ArtifactStore,
    DatasetStore,
    LocalArtifactStore,
    LocalDatasetStore,
    canonical_dataset_key,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)
SCRIPT_DIR = Path(__file__).resolve().parent
STRATEGY_SCHEMA_VERSION = "3.0.0"
CONFIG_HASH_SCHEME = "resolved_config_v1"


def resolve_code_version() -> str:
    """명시적 build 버전 또는 프로젝트 metadata에서 코드 버전을 읽는다."""
    build_version = os.environ.get("STOCKPULSE_BUILD_VERSION", "").strip()
    if build_version:
        return build_version

    pyproject_path = SCRIPT_DIR / "pyproject.toml"
    with pyproject_path.open("rb") as handle:
        project_version = tomllib.load(handle).get("project", {}).get("version")
    if not isinstance(project_version, str) or not project_version.strip():
        raise ValueError("research project version is missing from pyproject.toml")
    return project_version.strip()


def step_1_load_data(
    config: ResearchConfig,
    dataset_store: DatasetStore | None = None,
) -> dict[str, pl.DataFrame]:
    """Load, validate, and timestamp-align all configured Parquet files."""
    logger.info("Step 1: load and validate Parquet data")
    dataset_store = dataset_store or LocalDatasetStore(
        SCRIPT_DIR / config.data_dir,
        key_prefix="datasets/canonical",
    )
    stock_dfs: dict[str, pl.DataFrame] = {}
    required = {"timestamp", "open", "high", "low", "close", "volume"}

    for stock_code in config.target_stocks:
        key = canonical_dataset_key(stock_code, config.timeframe)
        if not dataset_store.exists(key):
            raise FileNotFoundError(f"missing dataset: {key}")
        df = dataset_store.read_frame(key)
        missing = required - set(df.columns)
        if missing:
            raise ValueError(f"{stock_code}: missing columns {sorted(missing)}")
        validate_ohlcv_dataframe(df, stock_code, config.timeframe)
        stock_dfs[stock_code] = df
        logger.info("[%s] loaded %d bars", stock_code, len(df))

    common_timestamps: set[datetime] | None = None
    for df in stock_dfs.values():
        values = set(df.get_column("timestamp").to_list())
        common_timestamps = (
            values
            if common_timestamps is None
            else common_timestamps & values
        )
    if not common_timestamps:
        raise ValueError("target stocks have no common timestamps")

    aligned = sorted(common_timestamps)
    if len(aligned) < 2:
        raise ValueError("insufficient common timestamps after alignment")
    for stock_code, df in stock_dfs.items():
        timestamp_dtype = df.schema["timestamp"]
        aligned_series = pl.Series(
            "timestamp",
            aligned,
            dtype=timestamp_dtype,
        )
        stock_dfs[stock_code] = (
            df.join(
                pl.DataFrame({"timestamp": aligned_series}),
                on="timestamp",
                how="semi",
            )
            .sort("timestamp")
        )
    logger.info(
        "timestamp alignment complete: %d common bars",
        len(aligned),
    )
    return stock_dfs


def validate_ohlcv_dataframe(
    df: pl.DataFrame,
    stock_code: str,
    timeframe: str,
) -> None:
    """공통 canonical OHLCV 계약으로 데이터를 검증한다."""
    validate_canonical_ohlcv_dataframe(df, stock_code, timeframe)


def step_2_compute_indicators(
    stock_dfs: dict[str, pl.DataFrame],
    config: ResearchConfig,
) -> dict[str, pl.DataFrame]:
    result: dict[str, pl.DataFrame] = {}
    for stock_code, df in stock_dfs.items():
        result[stock_code] = compute_all_indicators(
            df,
            mfi_period=config.indicators.mfi_period,
            atr_period=config.indicators.atr_period,
            adx_period=config.indicators.adx_period,
            ma_short=config.indicators.ma_short_period,
            ma_long=config.indicators.ma_long_period,
            vol_lookback=config.candle_patterns.volume_filter_lookback,
        )
    return result


def step_3_chart_patterns(
    stock_dfs: dict[str, pl.DataFrame],
    config: ResearchConfig,
) -> dict[str, dict[int, list[ChartPatternResult]]]:
    engine = ChartPatternEngine(config)
    grouped: dict[str, dict[int, list[ChartPatternResult]]] = {}
    for stock_code, df in stock_dfs.items():
        by_bar: dict[int, list[ChartPatternResult]] = {}
        for pattern in engine.analyze(df, stock_code):
            by_bar.setdefault(pattern.start_bar_index, []).append(pattern)
        grouped[stock_code] = by_bar
        logger.info(
            "[%s] detected %d patterns",
            stock_code,
            sum(len(items) for items in by_bar.values()),
        )
    return grouped


def step_4_market_analysis(
    stock_dfs: dict[str, pl.DataFrame],
    config: ResearchConfig,
) -> dict[int, MarketAnalysisResult]:
    engine = MarketAnalysisEngine(config)
    n_bars = len(next(iter(stock_dfs.values())))
    interval = config.market_analysis.analysis_interval_bars
    results: dict[int, MarketAnalysisResult] = {}
    current = MarketAnalysisResult()
    for index in range(n_bars):
        if index % interval == 0:
            current = engine.analyze(stock_dfs, index)
        results[index] = current
    return results


def step_5_6_backtest(
    stock_dfs: dict[str, pl.DataFrame],
    patterns_by_stock: dict[str, dict[int, list[ChartPatternResult]]],
    market_by_bar: dict[int, MarketAnalysisResult],
    config: ResearchConfig,
) -> tuple[PortfolioBacktestResult, Any]:
    result = run_portfolio_backtest(
        stock_dfs,
        patterns_by_stock,
        market_by_bar,
        config,
    )
    if not result.trades:
        raise RuntimeError("full-period backtest produced zero trades")
    if not abs(
        sum(trade.pnl for trade in result.trades)
        - (result.final_capital - result.initial_capital)
    ) <= 0.01:
        raise RuntimeError("trade PnL and final capital do not reconcile")

    wfo_summary = walk_forward_optimization(
        stock_dfs,
        patterns_by_stock,
        market_by_bar,
        config,
    )
    if not wfo_summary.research_gate_passed:
        logger.warning(
            "WFO research gate rejected the strategy: "
            "valid_windows=%d/%d, overfit=%s",
            wfo_summary.valid_windows,
            config.wfo.min_oos_windows,
            wfo_summary.is_overfit_warning,
        )
    return result, wfo_summary


def step_7_failure_analysis(
    result: PortfolioBacktestResult,
    stock_dfs: dict[str, pl.DataFrame],
    config: ResearchConfig,
):
    return FailureAnalysisEngine(config).analyze(result.trades, stock_dfs)


def step_8_generate_strategy(
    config: ResearchConfig,
    wfo_summary,
    failure_report,
    run_id: str,
    data_hash: str,
    config_hash: str,
    artifact_store: ArtifactStore | Path,
    research_gate_passed: bool | None = None,
) -> StrategyConfig:
    if isinstance(artifact_store, Path):
        artifact_store = LocalArtifactStore(artifact_store)
    final_gate = (
        wfo_summary.research_gate_passed
        if research_gate_passed is None
        else research_gate_passed
    )
    strategy = StrategyConfig(
        schema_version=STRATEGY_SCHEMA_VERSION,
        code_version=resolve_code_version(),
        market_data_mode=config.market_analysis.data_mode,
        run_id=run_id,
        data_hash=data_hash,
        config_hash=config_hash,
        config_hash_scheme=CONFIG_HASH_SCHEME,
        generated_at=_now(),
        target_stocks=config.target_stocks,
        entry_rules=StrategyEntryRules(
            wyckoff_min_confidence=config.wyckoff.min_confidence,
            mfi_oversold_threshold=config.indicators.mfi_oversold,
            mfi_overbought_threshold=config.indicators.mfi_overbought,
            adx_trend_threshold=config.indicators.adx_trend_threshold,
            adx_sideways_threshold=config.indicators.adx_sideways_threshold,
            volume_spike_ratio=config.wyckoff.volume_spike_ratio,
        ),
        exit_rules=StrategyExitRules(
            stop_loss_atr_multiplier=config.backtest.stop_loss_atr_multiplier,
            take_profit_atr_multiplier=config.backtest.take_profit_atr_multiplier,
            order_timeout_bars=config.backtest.order_timeout_bars,
            max_holding_bars=config.backtest.max_holding_bars,
            mfi_exit_enabled=True,
            ma_cross_exit_enabled=True,
        ),
        veto_rules=StrategyVetoRules(
            market_macro_risk_score_limit=(
                config.market_analysis.market_macro_risk_score_limit
            ),
            credit_deposit_ratio_limit=(
                config.market_analysis.credit_deposit_ratio_limit
            ),
            program_trading_confidence_boost=(
                config.market_analysis.confidence_boost_on_program
            ),
        ),
        position_sizing=StrategyPositionSizing(
            max_position_size_ratio=config.backtest.max_position_size_ratio,
            sector_mismatch_ratio=(
                config.market_analysis.sector_mismatch_position_ratio
            ),
            slippage_bps=config.backtest.slippage_bps,
            commission_rate=config.backtest.commission_rate,
            sell_tax_rate=config.backtest.sell_tax_rate,
            allow_fractional_shares=(
                config.backtest.allow_fractional_shares
            ),
            allow_short_selling=config.backtest.allow_short_selling,
        ),
        wfo_summary=StrategyWFOSummary(
            avg_sharpe=wfo_summary.avg_sharpe,
            std_sharpe=wfo_summary.std_sharpe,
            avg_win_rate=wfo_summary.avg_win_rate,
            max_mdd=wfo_summary.max_mdd,
            avg_profit_factor=wfo_summary.avg_profit_factor,
            total_oos_trades=wfo_summary.total_oos_trades,
            is_overfit_warning=wfo_summary.is_overfit_warning,
            n_windows=len(wfo_summary.windows),
            valid_windows=wfo_summary.valid_windows,
            research_gate_passed=final_gate,
        ),
        failure_analysis_summary=StrategyFailureSummary(
            total_trades=failure_report.total_trades,
            failed_trades=failure_report.failed_trades,
            top_failure_types=dict(
                sorted(
                    failure_report.failure_type_ratios.items(),
                    key=lambda item: item[1],
                    reverse=True,
                )[:3]
            ),
            suggested_config_delta=failure_report.suggested_config_delta,
            improvement_notes=failure_report.improvement_notes,
        ),
    )
    artifact_store.write_json(
        "strategy.json",
        strategy.model_dump(mode="json"),
    )
    StrategyConfig.model_validate_json(
        json.dumps(
            artifact_store.read_json("strategy.json"),
            ensure_ascii=False,
        )
    )
    return strategy


def step_9_save_performance(
    result: PortfolioBacktestResult,
    artifact_store: ArtifactStore | Path,
    run_id: str,
    data_hash: str,
    config_hash: str,
) -> None:
    if isinstance(artifact_store, Path):
        artifact_store = LocalArtifactStore(artifact_store)
    records = [
        {
            "run_id": run_id,
            "data_hash": data_hash,
            "config_hash": config_hash,
            **trade.model_dump(mode="python"),
            "direction": trade.direction.value,
            "wyckoff_phase": trade.wyckoff_phase.value,
        }
        for trade in result.trades
    ]
    artifact_store.write_frame("performance.parquet", pl.DataFrame(records))
    equity_records = [
        {"run_id": run_id, **point.model_dump(mode="python")}
        for point in result.equity_curve
    ]
    artifact_store.write_frame(
        "equity.parquet",
        pl.DataFrame(equity_records),
    )


def build_data_manifest(
    config: ResearchConfig,
    dataset_store: DatasetStore | None = None,
) -> tuple[list[dict[str, Any]], str]:
    dataset_store = dataset_store or LocalDatasetStore(
        SCRIPT_DIR / config.data_dir,
        key_prefix="datasets/canonical",
    )
    entries: list[dict[str, Any]] = []
    for stock_code in config.target_stocks:
        key = canonical_dataset_key(stock_code, config.timeframe)
        digest = dataset_store.sha256(key)
        entries.append(
            {
                "stock_code": stock_code,
                "path": key,
                "size": dataset_store.size(key),
                "sha256": digest,
            }
        )
    payload = json.dumps(
        entries,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return entries, hashlib.sha256(payload).hexdigest()


def resolved_config_hash(config: ResearchConfig) -> str:
    """상속을 포함해 해석된 전체 설정의 hash를 계산한다."""
    payload = json.dumps(
        config.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def main() -> None:
    config_override = os.environ.get("STOCKPULSE_CONFIG_PATH")
    config_path = (
        Path(config_override).resolve()
        if config_override
        else SCRIPT_DIR / "config.json"
    )
    output_dir = SCRIPT_DIR / "outputs"
    runs_dir = output_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_id = str(uuid.uuid4())
    started_at = _now()
    temp_dir = runs_dir / f".tmp-{run_id}"
    final_dir = runs_dir / run_id
    output_store = LocalArtifactStore(output_dir)
    config_hash = "unavailable"
    data_hash = "unavailable"

    output_store.write_json(
        "latest_run.json",
        {
            "run_id": run_id,
            "status": "running",
            "success": False,
            "started_at": started_at,
            "finished_at": None,
        },
    )

    try:
        config = ResearchConfig.from_file(config_path)
        config_hash = resolved_config_hash(config)
        dataset_store = LocalDatasetStore(
            SCRIPT_DIR / config.data_dir,
            key_prefix="datasets/canonical",
        )
        data_manifest, data_hash = build_data_manifest(
            config,
            dataset_store,
        )
        temp_dir.mkdir(parents=True, exist_ok=False)
        run_store = LocalArtifactStore(temp_dir)

        stock_dfs = step_1_load_data(config, dataset_store)
        data_lineage = build_dataset_lineage(
            research_root=SCRIPT_DIR,
            config=config,
            entries=data_manifest,
            aggregate_sha256=data_hash,
            stock_dfs=stock_dfs,
        )
        preflight = evaluate_preflight(config, data_lineage)
        if not preflight["ready"]:
            validation_summary = build_gate_summary(
                config=config,
                lineage=data_lineage,
                preflight=preflight,
                wfo_summary=None,
                result=None,
                robustness=None,
            )
            finished_at = _now()
            manifest = {
                "run_id": run_id,
                "status": "not_run",
                "success": False,
                "started_at": started_at,
                "finished_at": finished_at,
                "execution_profile": config.execution_profile,
                "config_hash": config_hash,
                "config_hash_scheme": CONFIG_HASH_SCHEME,
                "data_hash": data_hash,
                "data_lineage": data_lineage,
                "validation": validation_summary,
                "error": "실제 데이터 표본이 부족하여 검증을 실행하지 않았습니다",
            }
            run_store.write_json(
                "validation_summary.json",
                validation_summary,
            )
            run_store.write_json("manifest.json", manifest)
            os.replace(temp_dir, final_dir)
            output_store.write_json("latest_run.json", manifest)
            logger.warning(
                "Research validation not run: reasons=%s",
                validation_summary["gate_reasons"],
            )
            raise SystemExit(2)

        stock_dfs = step_2_compute_indicators(stock_dfs, config)
        patterns = step_3_chart_patterns(stock_dfs, config)
        market = step_4_market_analysis(stock_dfs, config)
        result, wfo_summary = step_5_6_backtest(
            stock_dfs,
            patterns,
            market,
            config,
        )
        failure_report = step_7_failure_analysis(
            result,
            stock_dfs,
            config,
        )
        robustness = run_robustness_validation(
            pipeline_module=sys.modules[__name__],
            config=config,
            stock_dfs=stock_dfs,
            patterns=patterns,
            market=market,
            baseline_result=result,
        )
        validation_summary = build_gate_summary(
            config=config,
            lineage=data_lineage,
            preflight=preflight,
            wfo_summary=wfo_summary,
            result=result,
            robustness=robustness,
        )
        step_8_generate_strategy(
            config,
            wfo_summary,
            failure_report,
            run_id,
            data_hash,
            config_hash,
            run_store,
            validation_summary["research_gate_passed"],
        )
        step_9_save_performance(
            result,
            run_store,
            run_id,
            data_hash,
            config_hash,
        )

        finished_at = _now()
        manifest = {
            "run_id": run_id,
            "status": "success",
            "success": True,
            "started_at": started_at,
            "finished_at": finished_at,
            "config_hash": config_hash,
            "config_hash_scheme": CONFIG_HASH_SCHEME,
            "data_hash": data_hash,
            "execution_profile": config.execution_profile,
            "data_lineage": data_lineage,
            "data_manifest": data_manifest,
            "validation": validation_summary,
            "metrics": {
                "trades": len(result.trades),
                "wfo_windows": len(wfo_summary.windows),
                "valid_oos_windows": wfo_summary.valid_windows,
                "oos_trades": wfo_summary.total_oos_trades,
                "initial_capital": result.initial_capital,
                "final_capital": result.final_capital,
                "sharpe": result.sharpe_ratio,
                "mdd": result.max_drawdown,
                "research_gate_passed": (
                    validation_summary["research_gate_passed"]
                ),
            },
        }
        run_store.write_json(
            "validation_summary.json",
            validation_summary,
        )
        run_store.write_json("manifest.json", manifest)
        os.replace(temp_dir, final_dir)
        pointer = {
            "run_id": run_id,
            "run_path": final_dir.relative_to(output_dir).as_posix(),
            "manifest": (
                final_dir / "manifest.json"
            ).relative_to(output_dir).as_posix(),
            "research_gate_passed": validation_summary[
                "research_gate_passed"
            ],
            "execution_profile": config.execution_profile,
            "validation_status": validation_summary["validation_status"],
        }
        output_store.write_json("current.json", pointer)
        output_store.write_json("latest_run.json", manifest)
        logger.info("pipeline completed: run_id=%s", run_id)
    except Exception as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        failed = {
            "run_id": run_id,
            "status": "failed",
            "success": False,
            "started_at": started_at,
            "finished_at": _now(),
            "config_hash": config_hash,
            "config_hash_scheme": CONFIG_HASH_SCHEME,
            "data_hash": data_hash,
            "error": str(exc),
        }
        output_store.write_json("latest_run.json", failed)
        logger.error("pipeline failed: %s", exc, exc_info=True)
        raise SystemExit(1) from exc


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _now() -> str:
    return datetime.now().astimezone().isoformat()


if __name__ == "__main__":
    main()
