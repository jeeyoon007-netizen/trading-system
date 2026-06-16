from __future__ import annotations

from pathlib import Path

import polars as pl

from live_engine.evaluator import (
    IncrementalSignalEvaluator,
    compute_batch_signals,
    replay_incremental,
)
from schemas import ResearchConfig


def _config() -> ResearchConfig:
    config = ResearchConfig.from_file("config.json")
    config.target_stocks = ["005930"]
    config.market_analysis.sector_map = {"005930": "반도체"}
    config.market_analysis.kospi_proxy_codes = ["005930"]
    return config


def _signature(signal):
    return (
        signal.stock_code,
        signal.timestamp,
        signal.direction,
        signal.pattern_name,
        round(signal.signal_strength, 9),
    )


def test_batch_characterization_and_incremental_signal_equivalence():
    config = _config()
    frame = (
        pl.read_parquet(Path("data/raw/005930/15m.parquet"))
        .sort("timestamp")
        .head(60)
    )
    batch = compute_batch_signals({"005930": frame}, config)

    assert [_signature(item) for item in batch] == [
        (
            "005930",
            frame.item(50, "timestamp"),
            batch[0].direction,
            "Strong Trend",
            0.686492928,
        )
    ]

    incremental = replay_incremental({"005930": frame}, config)
    assert [_signature(item) for item in incremental] == [
        _signature(item) for item in batch
    ]


def test_multi_stock_historical_replay_equivalence():
    config = ResearchConfig.from_file("config.json")
    codes = ["005930", "000660"]
    config.target_stocks = codes
    config.market_analysis.sector_map = {
        code: config.market_analysis.sector_map[code]
        for code in codes
    }
    config.market_analysis.kospi_proxy_codes = codes
    frames = {
        code: (
            pl.read_parquet(Path("data/raw") / code / "15m.parquet")
            .sort("timestamp")
            .head(60)
        )
        for code in codes
    }

    batch = compute_batch_signals(frames, config)
    incremental = replay_incremental(frames, config)

    assert [_signature(item) for item in incremental] == [
        _signature(item) for item in batch
    ]


def test_incomplete_and_duplicate_bar_are_idempotent():
    config = _config()
    row = (
        pl.read_parquet(Path("data/raw/005930/15m.parquet"))
        .sort("timestamp")
        .row(0, named=True)
    )
    evaluator = IncrementalSignalEvaluator(config)

    assert evaluator.push("005930", row, is_complete=False) == []
    assert evaluator.processed_bar_count == 0
    assert evaluator.push("005930", row, is_complete=True) == []
    assert evaluator.processed_bar_count == 1
    assert evaluator.push("005930", row, is_complete=True) == []
    assert evaluator.processed_bar_count == 1
