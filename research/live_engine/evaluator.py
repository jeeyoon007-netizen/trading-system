"""완료 봉 기반 incremental signal evaluator."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any

import polars as pl

from core.indicators import compute_all_indicators
from core.signals import evaluate_entry_conditions
from engines.chart_pattern_engine import ChartPatternEngine
from engines.market_analysis_engine import MarketAnalysisEngine
from schemas import MarketAnalysisResult, OHLCVBar, ResearchConfig, SignalEntry


def _indicator_frame(df: pl.DataFrame, config: ResearchConfig) -> pl.DataFrame:
    return compute_all_indicators(
        df,
        mfi_period=config.indicators.mfi_period,
        atr_period=config.indicators.atr_period,
        adx_period=config.indicators.adx_period,
        ma_short=config.indicators.ma_short_period,
        ma_long=config.indicators.ma_long_period,
        vol_lookback=config.candle_patterns.volume_filter_lookback,
    )


def compute_batch_signals(
    stock_dfs: dict[str, pl.DataFrame],
    config: ResearchConfig,
) -> list[SignalEntry]:
    """Research batch 계산 경계와 동일한 순서로 진입 신호를 생성한다."""
    indicator_frames = {
        code: _indicator_frame(df.sort("timestamp"), config)
        for code, df in stock_dfs.items()
    }
    pattern_engine = ChartPatternEngine(config)
    patterns = {
        code: _group_patterns(pattern_engine.analyze(df, code))
        for code, df in indicator_frames.items()
    }
    market_engine = MarketAnalysisEngine(config)
    market = MarketAnalysisResult()
    interval = config.market_analysis.analysis_interval_bars
    signals: list[SignalEntry] = []
    bar_count = len(next(iter(indicator_frames.values())))
    for index in range(bar_count):
        if index % interval == 0:
            market = market_engine.analyze(indicator_frames, index)
        for code, df in indicator_frames.items():
            signal = evaluate_entry_conditions(
                df.row(index, named=True),
                index,
                code,
                patterns[code].get(index, []),
                market,
                config,
            )
            if signal is not None:
                signals.append(signal)
    return signals


class IncrementalSignalEvaluator:
    """한 번에 하나의 완료 봉을 받아 Research 계산 함수를 재사용한다."""

    def __init__(
        self,
        config: ResearchConfig,
        *,
        input_schemas: dict[str, dict[str, pl.DataType]] | None = None,
    ) -> None:
        self._config = config
        self._input_schemas = input_schemas or {}
        self._bars: dict[str, dict[datetime, OHLCVBar]] = defaultdict(dict)
        self._processed_timestamps: set[datetime] = set()
        self._market = MarketAnalysisResult()

    def push(
        self,
        stock_code: str,
        bar: OHLCVBar | dict[str, Any],
        *,
        is_complete: bool,
    ) -> list[SignalEntry]:
        if stock_code not in self._config.target_stocks:
            raise ValueError(f"unknown target stock: {stock_code}")
        if not is_complete:
            return []

        normalized = (
            bar if isinstance(bar, OHLCVBar) else OHLCVBar.model_validate(bar)
        )
        existing = self._bars[stock_code].get(normalized.timestamp)
        if existing is not None:
            if existing != normalized:
                raise ValueError("duplicate timestamp contains different OHLCV")
            return []
        self._bars[stock_code][normalized.timestamp] = normalized

        emitted: list[SignalEntry] = []
        for timestamp in self._ready_timestamps():
            emitted.extend(self._evaluate_timestamp(timestamp))
            self._processed_timestamps.add(timestamp)
        return emitted

    @property
    def processed_bar_count(self) -> int:
        return len(self._processed_timestamps)

    def _ready_timestamps(self) -> list[datetime]:
        common: set[datetime] | None = None
        for code in self._config.target_stocks:
            timestamps = set(self._bars[code])
            common = timestamps if common is None else common & timestamps
        return sorted((common or set()) - self._processed_timestamps)

    def _evaluate_timestamp(self, timestamp: datetime) -> list[SignalEntry]:
        common = sorted(
            set.intersection(
                *(
                    set(self._bars[code])
                    for code in self._config.target_stocks
                )
            )
        )
        prefix = [value for value in common if value <= timestamp]
        raw_frames = {
            code: self._build_frame(code, prefix)
            for code in self._config.target_stocks
        }
        frames = {
            code: _indicator_frame(df, self._config)
            for code, df in raw_frames.items()
        }
        index = len(prefix) - 1
        if index % self._config.market_analysis.analysis_interval_bars == 0:
            self._market = MarketAnalysisEngine(self._config).analyze(
                frames,
                index,
            )

        pattern_engine = ChartPatternEngine(self._config)
        signals: list[SignalEntry] = []
        for code, df in frames.items():
            current_patterns = [
                item
                for item in pattern_engine.analyze(df, code)
                if item.start_bar_index == index
            ]
            signal = evaluate_entry_conditions(
                df.row(index, named=True),
                index,
                code,
                current_patterns,
                self._market,
                self._config,
            )
            if signal is not None:
                signals.append(signal)
        return signals

    def _build_frame(
        self,
        stock_code: str,
        timestamps: list[datetime],
    ) -> pl.DataFrame:
        frame = pl.DataFrame(
            [
                self._bars[stock_code][value].model_dump(mode="python")
                for value in timestamps
            ]
        )
        schema = self._input_schemas.get(stock_code)
        if schema:
            frame = frame.cast(
                {
                    column: dtype
                    for column, dtype in schema.items()
                    if column in frame.columns
                }
            )
        return frame


def replay_incremental(
    stock_dfs: dict[str, pl.DataFrame],
    config: ResearchConfig,
) -> list[SignalEntry]:
    """원본 dtype을 보존해 historical DataFrame을 봉 단위로 replay한다."""
    sorted_frames = {
        code: frame.sort("timestamp")
        for code, frame in stock_dfs.items()
    }
    common_timestamps = sorted(
        set.intersection(
            *(
                set(frame.get_column("timestamp").to_list())
                for frame in sorted_frames.values()
            )
        )
    )
    rows = {
        code: {
            row["timestamp"]: row
            for row in frame.iter_rows(named=True)
        }
        for code, frame in sorted_frames.items()
    }
    evaluator = IncrementalSignalEvaluator(
        config,
        input_schemas={
            code: dict(frame.schema)
            for code, frame in sorted_frames.items()
        },
    )
    signals: list[SignalEntry] = []
    for timestamp in common_timestamps:
        for code in config.target_stocks:
            signals.extend(
                evaluator.push(
                    code,
                    rows[code][timestamp],
                    is_complete=True,
                )
            )
    return signals


def _group_patterns(items):
    grouped = {}
    for item in items:
        grouped.setdefault(item.start_bar_index, []).append(item)
    return grouped
