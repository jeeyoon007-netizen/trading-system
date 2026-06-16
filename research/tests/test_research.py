from __future__ import annotations

import json
import math
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import polars as pl
import pytest
from pydantic import ValidationError

import core.backtest as backtest_module
from core.backtest import run_portfolio_backtest, walk_forward_optimization
from engines.chart_pattern_engine import ChartPatternEngine
from pipeline import (
    resolve_code_version,
    step_1_load_data,
    step_8_generate_strategy,
    validate_ohlcv_dataframe,
)
from schemas import (
    ChartPatternResult,
    Direction,
    EquityPoint,
    MarketAnalysisResult,
    PortfolioBacktestResult,
    ResearchConfig,
    TradeRecord,
    WyckoffPhase,
)
from verify import verify_outputs

LEGACY_RUN_ID = "69903476-a3fe-4d07-9fdf-221b83aed110"


@pytest.fixture
def config() -> ResearchConfig:
    return ResearchConfig(
        target_stocks=["TEST"],
        market_analysis={
            "sector_map": {"TEST": "test"},
            "kospi_proxy_codes": ["TEST"],
        },
        wfo={
            "in_sample_months": 2,
            "out_of_sample_months": 1,
            "min_trades_per_window": 1,
            "min_oos_windows": 3,
            "parameter_grid": [
                {
                    "stop_loss_atr_multiplier": 1.0,
                    "take_profit_atr_multiplier": 2.0,
                },
                {
                    "stop_loss_atr_multiplier": 2.0,
                    "take_profit_atr_multiplier": 3.0,
                },
                {
                    "stop_loss_atr_multiplier": 2.5,
                    "take_profit_atr_multiplier": 4.0,
                },
            ],
        },
    )


@pytest.fixture
def artifact_tmp_path():
    path = Path("tests") / "_artifact_tmp" / str(uuid4())
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _copy_legacy_output_set(destination: Path) -> Path:
    output_dir = destination / "outputs"
    run_path = Path("outputs") / "runs" / LEGACY_RUN_ID
    copied_run_path = output_dir / "runs" / LEGACY_RUN_ID
    shutil.copytree(run_path, copied_run_path)
    manifest = json.loads(
        (run_path / "manifest.json").read_text(encoding="utf-8")
    )
    (output_dir / "current.json").write_text(
        json.dumps(
            {
                "run_id": LEGACY_RUN_ID,
                "run_path": f"runs/{LEGACY_RUN_ID}",
                "manifest": f"runs/{LEGACY_RUN_ID}/manifest.json",
                "deployment_approved": manifest["metrics"][
                    "strategy_approved"
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (output_dir / "latest_run.json").write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8",
    )
    return output_dir


def _indicator_data(
    closes: list[float],
    *,
    start: datetime | None = None,
) -> pl.DataFrame:
    start = start or datetime(2025, 1, 2, 9)
    timestamps = [start + timedelta(minutes=15 * i) for i in range(len(closes))]
    highs = [value + 1 for value in closes]
    lows = [value - 1 for value in closes]
    return pl.DataFrame(
        {
            "timestamp": timestamps,
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [1_000] * len(closes),
            "atr": [1.0] * len(closes),
            "mfi": [50.0] * len(closes),
            "adx": [30.0] * len(closes),
            "plus_di": [25.0] * len(closes),
            "minus_di": [15.0] * len(closes),
            "ma_short": closes,
            "ma_long": closes,
            "ma_cross": [0] * len(closes),
            "vol_ma": [1_000.0] * len(closes),
            "vol_ratio": [1.0] * len(closes),
            "is_up_bar": [True] * len(closes),
            "support_level": [min(closes)] * len(closes),
            "resistance_level": [max(closes)] * len(closes),
        }
    )


def test_price_structure_prefix_invariance(config):
    closes = [9 + i * 0.01 for i in range(70)]
    data = _indicator_data(closes)
    highs = data.get_column("high").to_list()
    lows = data.get_column("low").to_list()
    for index, high in ((5, 12.0), (10, 15.0), (15, 12.2), (24, 13.0), (30, 13.1)):
        highs[index] = high
    for index in (5, 10, 15, 24, 30):
        for offset in (-2, -1, 1, 2):
            highs[index + offset] = min(highs[index + offset], highs[index] - 1)
    for index, low in (
        (35, 7.0),
        (40, 4.0),
        (45, 7.2),
        (52, 6.5),
        (58, 6.6),
    ):
        lows[index] = low
    for index in (35, 40, 45, 52, 58):
        for offset in (-2, -1, 1, 2):
            lows[index + offset] = max(lows[index + offset], lows[index] + 1)
    data = data.with_columns(
        pl.Series("high", highs),
        pl.Series("low", lows),
    )

    engine = ChartPatternEngine(config)
    prefix_end = 64
    full = engine.analyze(data, "TEST")
    prefix = engine.analyze(data.slice(0, prefix_end + 1), "TEST")
    full_prefix = [
        result for result in full if result.start_bar_index <= prefix_end
    ]
    structure_names = {
        "Head and Shoulders",
        "Inverse Head and Shoulders",
        "Double Top",
        "Double Bottom",
    }
    detected_names = {
        item.pattern_name
        for item in prefix
        if item.pattern_name in structure_names
    }
    assert detected_names == structure_names

    def signature(item):
        return (
            item.pattern_name,
            item.direction,
            item.start_bar_index,
            item.support_level,
            item.resistance_level,
            item.wyckoff_phase,
        )

    assert [signature(item) for item in full_prefix] == [
        signature(item) for item in prefix
    ]


def _trade_data(prices: list[tuple[float, float, float, float]]) -> pl.DataFrame:
    start = datetime(2025, 1, 2, 9)
    count = len(prices)
    return pl.DataFrame(
        {
            "timestamp": [start + timedelta(minutes=15 * i) for i in range(count)],
            "open": [item[0] for item in prices],
            "high": [item[1] for item in prices],
            "low": [item[2] for item in prices],
            "close": [item[3] for item in prices],
            "volume": [1_000] * count,
            "atr": [2.0] * count,
            "mfi": [50.0] * count,
            "adx": [30.0] * count,
            "plus_di": [25.0] * count,
            "minus_di": [15.0] * count,
            "ma_short": [100.0] * count,
            "ma_long": [99.0] * count,
            "ma_cross": [0] * count,
            "vol_ratio": [1.0] * count,
        }
    )


def _pattern(direction: Direction) -> ChartPatternResult:
    return ChartPatternResult(
        pattern_name="Test Pattern",
        confidence=0.9,
        start_bar_index=0,
        direction=direction,
        wyckoff_phase=(
            WyckoffPhase.MARKUP
            if direction == Direction.BULLISH
            else WyckoffPhase.MARKDOWN
        ),
        support_level=90.0,
        resistance_level=110.0,
        adx_value=30.0,
        mfi_value=50.0,
    )


def _market(count: int) -> dict[int, MarketAnalysisResult]:
    return {
        index: MarketAnalysisResult(leading_sectors=["test"])
        for index in range(count)
    }


def test_long_ledger_reconciles_and_stop_uses_fill_price(config):
    config.backtest.initial_capital = 10_000
    config.backtest.max_position_size_ratio = 0.5
    config.backtest.slippage_bps = 0
    config.backtest.commission_rate = 0.001
    config.backtest.sell_tax_rate = 0.002
    config.backtest.stop_loss_atr_multiplier = 2.0
    data = _trade_data(
        [
            (80, 81, 79, 80),
            (100, 101, 99, 100),
            (99, 100, 95, 97),
            (97, 98, 96, 97),
        ]
    )
    result = run_portfolio_backtest(
        {"TEST": data},
        {"TEST": {0: [_pattern(Direction.BULLISH)]}},
        _market(len(data)),
        config,
    )

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.exit_reason == "stop_loss_atr"
    assert trade.exit_price == pytest.approx(96.0)
    assert trade.quantity == math.floor(trade.quantity)
    assert sum(item.pnl for item in result.trades) == pytest.approx(
        result.final_capital - result.initial_capital,
        abs=0.01,
    )


def test_short_ledger_reconciles_when_explicitly_enabled(config):
    config.backtest.initial_capital = 10_000
    config.backtest.max_position_size_ratio = 0.5
    config.backtest.allow_short_selling = True
    config.backtest.slippage_bps = 0
    config.backtest.commission_rate = 0.001
    config.backtest.sell_tax_rate = 0.002
    config.backtest.max_holding_bars = 2
    data = _trade_data(
        [
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (96, 97, 95, 96),
            (95, 96, 94, 95),
        ]
    )
    result = run_portfolio_backtest(
        {"TEST": data},
        {"TEST": {0: [_pattern(Direction.BEARISH)]}},
        _market(len(data)),
        config,
    )
    assert len(result.trades) == 1
    assert result.trades[0].direction == Direction.BEARISH
    assert sum(item.pnl for item in result.trades) == pytest.approx(
        result.final_capital - result.initial_capital,
        abs=0.01,
    )


def test_bearish_signal_is_not_ordered_when_short_selling_disabled(config):
    data = _trade_data([(100, 101, 99, 100)] * 3)
    result = run_portfolio_backtest(
        {"TEST": data},
        {"TEST": {0: [_pattern(Direction.BEARISH)]}},
        _market(len(data)),
        config,
    )
    assert result.trades == []
    assert result.order_events == []


def test_order_submission_and_end_of_data_cancellation(config):
    data = _trade_data([(100, 101, 99, 100)] * 2)
    result = run_portfolio_backtest(
        {"TEST": data},
        {"TEST": {1: [_pattern(Direction.BULLISH)]}},
        _market(len(data)),
        config,
    )
    assert [event.status.value for event in result.order_events] == [
        "submitted",
        "cancelled",
    ]
    assert result.order_events[-1].reason == "end_of_data"


def test_signal_fills_on_next_bar_open_without_lookahead(config):
    config.backtest.initial_capital = 10_000
    config.backtest.max_position_size_ratio = 1.0
    config.backtest.slippage_bps = 0
    config.backtest.commission_rate = 0
    config.backtest.sell_tax_rate = 0
    config.backtest.max_holding_bars = 1
    data = _trade_data(
        [
            (100, 200, 90, 150),
            (120, 121, 119, 120),
            (130, 131, 129, 130),
        ]
    )

    result = run_portfolio_backtest(
        {"TEST": data},
        {"TEST": {0: [_pattern(Direction.BULLISH)]}},
        _market(len(data)),
        config,
    )

    assert len(result.trades) == 1
    assert result.trades[0].entry_time == data.item(1, "timestamp")
    assert result.trades[0].entry_price == pytest.approx(120.0)
    assert result.trades[0].entry_price != pytest.approx(100.0)


def _fake_trade() -> TradeRecord:
    now = datetime(2025, 1, 1)
    return TradeRecord(
        stock_code="TEST",
        direction=Direction.BULLISH,
        entry_price=100,
        exit_price=101,
        entry_time=now,
        exit_time=now + timedelta(days=1),
        pnl=1,
        pnl_pct=0.01,
        holding_bars=1,
        max_adverse_excursion=0,
        exit_reason="test",
        pattern_name="test",
        wyckoff_phase=WyckoffPhase.MARKUP,
        market_risk_score=0,
        atr_at_entry=1,
        signal_strength=1,
        quantity=1,
        entry_fee=0,
        exit_fee=0,
        tax=0,
    )


def test_wfo_applies_is_selected_parameters_to_oos(config, monkeypatch):
    start = datetime(2024, 1, 1)
    dates = [start + timedelta(days=index) for index in range(400)]
    data = pl.DataFrame(
        {
            "timestamp": dates,
            "open": [100.0] * len(dates),
            "high": [101.0] * len(dates),
            "low": [99.0] * len(dates),
            "close": [100.0] * len(dates),
            "volume": [1_000] * len(dates),
        }
    )
    calls: list[float] = []

    def fake_run(stock_dfs, patterns, market, run_config):
        selected = run_config.backtest.stop_loss_atr_multiplier
        calls.append(selected)
        trade = _fake_trade()
        return PortfolioBacktestResult(
            trades=[trade],
            equity_curve=[
                EquityPoint(
                    timestamp=dates[0],
                    cash=10_000,
                    equity=10_000,
                ),
                EquityPoint(
                    timestamp=dates[1],
                    cash=10_001,
                    equity=10_001,
                ),
            ],
            order_events=[],
            initial_capital=10_000,
            final_capital=10_001,
            sharpe_ratio=selected,
            max_drawdown=0,
        )

    monkeypatch.setattr(backtest_module, "run_portfolio_backtest", fake_run)
    summary = walk_forward_optimization(
        {"TEST": data},
        {"TEST": {}},
        {},
        config,
    )

    assert summary.valid_windows >= 3
    assert summary.research_gate_passed
    assert all(
        window.selected_parameters["stop_loss_atr_multiplier"] == 2.5
        for window in summary.windows
    )
    assert all(calls[index] == 2.5 for index in range(3, len(calls), 4))


def test_wfo_supports_four_week_day_windows(config, monkeypatch):
    config.wfo.in_sample_days = 10
    config.wfo.out_of_sample_days = 5
    config.wfo.min_oos_windows = 2
    start = datetime(2026, 1, 1)
    dates = [start + timedelta(days=index) for index in range(25)]
    data = pl.DataFrame(
        {
            "timestamp": dates,
            "open": [100.0] * len(dates),
            "high": [101.0] * len(dates),
            "low": [99.0] * len(dates),
            "close": [100.0] * len(dates),
            "volume": [1_000] * len(dates),
        }
    )

    def fake_run(stock_dfs, patterns, market, run_config):
        trade = _fake_trade()
        return PortfolioBacktestResult(
            trades=[trade],
            equity_curve=[],
            order_events=[],
            initial_capital=10_000,
            final_capital=10_001,
            sharpe_ratio=1.0,
            max_drawdown=0.0,
        )

    monkeypatch.setattr(backtest_module, "run_portfolio_backtest", fake_run)
    summary = walk_forward_optimization(
        {"TEST": data},
        {"TEST": {}},
        {},
        config,
    )

    assert len(summary.windows) == 2
    assert summary.valid_windows == 2


@pytest.mark.parametrize(
    "payload",
    [
        {"target_stocks": []},
        {
            "target_stocks": ["TEST"],
            "market_analysis": {"sector_map": {"TEST": "test"}},
            "backtest": {"commission_rate": -0.1},
        },
        {
            "target_stocks": ["TEST"],
            "market_analysis": {"sector_map": {"TEST": "test"}},
            "indicators": {
                "mfi_oversold": 80,
                "mfi_overbought": 20,
            },
        },
    ],
)
def test_invalid_config_is_rejected(payload):
    with pytest.raises(ValidationError):
        ResearchConfig(**payload)


def test_invalid_ohlcv_is_rejected():
    timestamps = [
        datetime(2025, 1, 2, 9),
        datetime(2025, 1, 2, 9, 30),
    ]
    df = pl.DataFrame(
        {
            "timestamp": timestamps,
            "open": [100.0, 100.0],
            "high": [101.0, 99.0],
            "low": [99.0, 98.0],
            "close": [100.0, 100.0],
            "volume": [1_000, 1_000],
        }
    )
    with pytest.raises(ValueError):
        validate_ohlcv_dataframe(df, "TEST", "15m")


def test_load_data_preserves_millisecond_timestamp_precision(
    artifact_tmp_path,
):
    data_dir = artifact_tmp_path / "data"
    timestamps = pl.Series(
        "timestamp",
        [
            datetime(2025, 1, 2, 9),
            datetime(2025, 1, 2, 9, 15),
        ],
        dtype=pl.Datetime("ms"),
    )
    for stock_code in ("A", "B"):
        path = data_dir / stock_code / "15m.parquet"
        path.parent.mkdir(parents=True)
        pl.DataFrame(
            {
                "timestamp": timestamps,
                "open": [100.0, 101.0],
                "high": [101.0, 102.0],
                "low": [99.0, 100.0],
                "close": [100.0, 101.0],
                "volume": [1000.0, 1100.0],
            }
        ).write_parquet(path)
    config = ResearchConfig(
        target_stocks=["A", "B"],
        data_dir=str(data_dir.resolve()),
        market_analysis={
            "sector_map": {"A": "test", "B": "test"},
            "kospi_proxy_codes": ["A"],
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

    loaded = step_1_load_data(config)

    assert loaded["A"].schema["timestamp"] == pl.Datetime("ms")
    assert loaded["A"].height == 2


def test_verify_rejects_latest_failed_run():
    output_dir = Path("tests") / "_verify_tmp" / "outputs"
    shutil.rmtree(output_dir.parent, ignore_errors=True)
    output_dir.mkdir(parents=True)
    try:
        (output_dir / "latest_run.json").write_text(
            json.dumps(
                {
                    "run_id": "failed-run",
                    "status": "failed",
                    "success": False,
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="latest pipeline run failed"):
            verify_outputs(output_dir)
    finally:
        shutil.rmtree(output_dir.parent, ignore_errors=True)


def test_existing_legacy_run_artifact_is_verified(artifact_tmp_path):
    output_dir = _copy_legacy_output_set(artifact_tmp_path)
    manifest = verify_outputs(output_dir)

    assert manifest["status"] == "success"


def test_legacy_strategy_loader_migrates_gate_and_version():
    payload = json.loads(
        (
            Path("outputs")
            / "runs"
            / LEGACY_RUN_ID
            / "strategy.json"
        ).read_text(encoding="utf-8")
    )

    from schemas import StrategyConfig

    strategy = StrategyConfig.from_artifact(payload)

    assert strategy.schema_version == "1.0.0"
    assert strategy.config_hash_scheme == "file_bytes_v1"
    assert strategy.code_version == payload["version"]
    assert strategy.market_data_mode == "simulation"
    assert (
        strategy.wfo_summary.research_gate_passed
        is payload["wfo_summary"]["approved"]
    )


def test_new_strategy_artifact_is_created_without_legacy_approval_fields(
    config,
    artifact_tmp_path,
):
    wfo_summary = SimpleNamespace(
        avg_sharpe=1.2,
        std_sharpe=0.1,
        avg_win_rate=0.55,
        max_mdd=0.08,
        avg_profit_factor=1.4,
        total_oos_trades=30,
        is_overfit_warning=False,
        windows=[object(), object(), object()],
        valid_windows=3,
        research_gate_passed=True,
    )
    failure_report = SimpleNamespace(
        total_trades=30,
        failed_trades=10,
        failure_type_ratios={"pattern_failure": 1.0},
        suggested_config_delta={},
        improvement_notes=[],
    )

    strategy = step_8_generate_strategy(
        config,
        wfo_summary,
        failure_report,
        "new-run",
        "data-hash",
        "config-hash",
        artifact_tmp_path,
    )
    payload = json.loads(
        (artifact_tmp_path / "strategy.json").read_text(encoding="utf-8")
    )

    assert strategy.code_version == resolve_code_version()
    assert payload["schema_version"] == "3.0.0"
    assert payload["config_hash_scheme"] == "resolved_config_v1"
    assert payload["market_data_mode"] == "simulation"
    assert payload["wfo_summary"]["research_gate_passed"] is True
    assert "version" not in payload
    assert "approved" not in payload["wfo_summary"]


def test_new_schema_run_artifact_is_verified(artifact_tmp_path):
    output_dir = _copy_legacy_output_set(artifact_tmp_path)
    current_path = output_dir / "current.json"
    current = json.loads(current_path.read_text(encoding="utf-8"))
    run_dir = output_dir / current["run_path"]

    strategy_path = run_dir / "strategy.json"
    strategy = json.loads(strategy_path.read_text(encoding="utf-8"))
    strategy["schema_version"] = "2.0.0"
    strategy["code_version"] = strategy.pop("version")
    strategy["market_data_mode"] = "simulation"
    strategy["wfo_summary"]["research_gate_passed"] = (
        strategy["wfo_summary"].pop("approved")
    )
    strategy_path.write_text(
        json.dumps(strategy, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    current["research_gate_passed"] = current.pop("deployment_approved")
    current_path.write_text(
        json.dumps(current, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    for manifest_path in (
        run_dir / "manifest.json",
        output_dir / "latest_run.json",
    ):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["metrics"]["research_gate_passed"] = (
            manifest["metrics"].pop("strategy_approved")
        )
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    manifest = verify_outputs(output_dir)

    assert manifest["status"] == "success"
