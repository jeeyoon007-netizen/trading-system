"""
StockPulse Research Layer — Pydantic 스키마 정의

모든 엔진 간 데이터 교환의 계약서 역할을 합니다.
엔진이 서로를 직접 참조하지 않고 스키마를 통해서만 통신합니다.
"""

from __future__ import annotations

import json
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

class StrictBaseModel(BaseModel):
    model_config = ConfigDict(extra="forbid")



# ─── Enums ──────────────────────────────────────────────────────────────────────


class Direction(str, Enum):
    """매매 방향"""
    BULLISH = "bullish"
    BEARISH = "bearish"
    NEUTRAL = "neutral"


class WyckoffPhase(str, Enum):
    """Wyckoff 시장 국면"""
    ACCUMULATION = "accumulation"
    MARKUP = "markup"
    DISTRIBUTION = "distribution"
    MARKDOWN = "markdown"
    UNKNOWN = "unknown"


class FSMState(str, Enum):
    """포지션 상태 머신"""
    IDLE = "IDLE"
    SIGNAL_DETECTED = "SIGNAL_DETECTED"
    ORDER_SUBMITTED = "ORDER_SUBMITTED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    EXIT_PENDING = "EXIT_PENDING"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"
    ERROR = "ERROR"


class OrderStatus(str, Enum):
    """백테스트 주문 상태."""
    SUBMITTED = "submitted"
    FILLED = "filled"
    CANCELLED = "cancelled"


class FailureType(str, Enum):
    """실패 유형 분류"""
    PATTERN_FAILURE = "pattern_failure"
    TIMING_FAILURE = "timing_failure"
    MARKET_CONTEXT_FAILURE = "market_context_failure"
    SECTOR_ROTATION_FAILURE = "sector_rotation_failure"
    VOLATILITY_SPIKE_FAILURE = "volatility_spike_failure"
    FALSE_BREAKOUT_FAILURE = "false_breakout_failure"


# ─── 원시 데이터 스키마 ─────────────────────────────────────────────────────────


class OHLCVBar(StrictBaseModel):
    """15분봉/일봉 OHLCV 원시 데이터 단위"""
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int


# ─── 엔진 출력 스키마 ──────────────────────────────────────────────────────────


class ChartPatternResult(StrictBaseModel):
    """차트 패턴 엔진 출력 — 단일 패턴 탐지 결과"""
    pattern_name: str
    confidence: float = Field(ge=0.0, le=1.0)
    start_bar_index: int
    direction: Direction
    wyckoff_phase: WyckoffPhase
    support_level: Optional[float] = None
    resistance_level: Optional[float] = None
    adx_value: Optional[float] = None
    mfi_value: Optional[float] = None


class MarketAnalysisResult(StrictBaseModel):
    """시장 분석 엔진 출력 — 시장 환경 판단 결과"""
    leading_sectors: list[str] = Field(default_factory=list)
    sector_scores: dict[str, float] = Field(default_factory=dict)
    simulated_foreign_net_direction: Direction = Direction.NEUTRAL
    simulated_institutional_net_direction: Direction = Direction.NEUTRAL
    risk_score: float = Field(ge=0, le=100, default=0)
    simulated_credit_deposit_ratio: float = 0.0
    simulated_program_trading_dominant: bool = False
    is_vetoed: bool = False
    veto_reason: Optional[str] = None


class SignalEntry(StrictBaseModel):
    """두 엔진 결과를 결합한 최종 진입/청산 시그널"""
    stock_code: str
    direction: Direction
    entry_price: float
    stop_loss_price: float
    take_profit_price: float
    signal_strength: float = Field(ge=0.0, le=1.0)
    timestamp: datetime
    pattern_name: str
    wyckoff_phase: WyckoffPhase
    market_risk_score: float
    position_size_ratio: float = Field(ge=0.0, le=1.0)


# ─── 백테스트 레코드 ──────────────────────────────────────────────────────────


class TradeRecord(StrictBaseModel):
    """개별 거래 기록"""
    stock_code: str
    direction: Direction
    entry_price: float
    exit_price: float
    entry_time: datetime
    exit_time: datetime
    pnl: float
    pnl_pct: float
    holding_bars: int
    max_adverse_excursion: float  # MAE
    exit_reason: str
    pattern_name: str
    wyckoff_phase: WyckoffPhase
    market_risk_score: float
    atr_at_entry: float
    signal_strength: float
    quantity: float = Field(gt=0)
    entry_fee: float = Field(ge=0)
    exit_fee: float = Field(ge=0)
    tax: float = Field(ge=0)


class EquityPoint(StrictBaseModel):
    """시간순 포트폴리오 자본 곡선의 한 점."""
    timestamp: datetime
    cash: float
    equity: float


class OrderEvent(StrictBaseModel):
    """주문 제출, 체결, 취소 이벤트."""
    stock_code: str
    status: OrderStatus
    timestamp: datetime
    direction: Direction
    reason: Optional[str] = None


class PortfolioBacktestResult(StrictBaseModel):
    """원장과 거래를 함께 반환하는 백테스트 결과."""
    trades: list[TradeRecord]
    equity_curve: list[EquityPoint]
    order_events: list[OrderEvent]
    initial_capital: float
    final_capital: float
    sharpe_ratio: float
    max_drawdown: float


class FailedTrade(StrictBaseModel):
    """실패한 거래 상세"""
    trade: TradeRecord
    failure_type: FailureType
    failure_detail: str


class FailureReport(StrictBaseModel):
    """실패 분석 엔진 출력"""
    total_trades: int
    failed_trades: int
    failure_type_counts: dict[str, int] = Field(default_factory=dict)
    failure_type_ratios: dict[str, float] = Field(default_factory=dict)
    failed_trade_details: list[FailedTrade] = Field(default_factory=list)
    consecutive_loss_streaks: list[dict[str, Any]] = Field(default_factory=list)
    suggested_config_delta: dict[str, float] = Field(default_factory=dict)
    improvement_notes: list[str] = Field(default_factory=list)


# ─── WFO 결과 ──────────────────────────────────────────────────────────────────


class WFOWindowResult(StrictBaseModel):
    """WFO 단일 윈도우 결과"""
    window_index: int
    in_sample_start: datetime
    in_sample_end: datetime
    out_of_sample_start: datetime
    out_of_sample_end: datetime
    total_trades: int
    winning_trades: int
    win_rate: float
    total_pnl: float
    total_pnl_pct: float
    sharpe_ratio: float
    max_drawdown: float
    profit_factor: float
    avg_win: float
    avg_loss: float
    selected_parameters: dict[str, float]
    in_sample_score: Optional[float] = None
    out_of_sample_score: Optional[float] = None
    status: Literal["valid", "insufficient_data"]


class WFOSummary(StrictBaseModel):
    """WFO 전체 요약"""
    windows: list[WFOWindowResult]
    avg_sharpe: float
    std_sharpe: float
    avg_win_rate: float
    max_mdd: float
    avg_profit_factor: float
    total_oos_trades: int
    is_overfit_warning: bool  # std_sharpe > avg_sharpe 이면 True
    valid_windows: int
    research_gate_passed: bool

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_gate_field(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        migrated = dict(value)
        legacy_value = migrated.pop("approved", None)
        if "research_gate_passed" not in migrated and isinstance(
            legacy_value,
            bool,
        ):
            migrated["research_gate_passed"] = legacy_value
        return migrated


# ─── 최종 출력 (strategy.json) ─────────────────────────────────────────────────


class StrategyEntryRules(StrictBaseModel):
    wyckoff_min_confidence: float
    mfi_oversold_threshold: float
    mfi_overbought_threshold: float
    adx_trend_threshold: float
    adx_sideways_threshold: float
    volume_spike_ratio: float

class StrategyExitRules(StrictBaseModel):
    stop_loss_atr_multiplier: float
    take_profit_atr_multiplier: float
    order_timeout_bars: int
    max_holding_bars: int
    mfi_exit_enabled: bool
    ma_cross_exit_enabled: bool

class StrategyVetoRules(StrictBaseModel):
    market_macro_risk_score_limit: float
    credit_deposit_ratio_limit: float
    program_trading_confidence_boost: float

class StrategyPositionSizing(StrictBaseModel):
    max_position_size_ratio: float
    sector_mismatch_ratio: float
    slippage_bps: float
    commission_rate: float
    sell_tax_rate: float
    allow_fractional_shares: bool
    allow_short_selling: bool

class StrategyWFOSummary(StrictBaseModel):
    avg_sharpe: float
    std_sharpe: float
    avg_win_rate: float
    max_mdd: float
    avg_profit_factor: float
    total_oos_trades: int
    is_overfit_warning: bool
    n_windows: int
    valid_windows: int
    research_gate_passed: bool

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_gate_field(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        migrated = dict(value)
        legacy_value = migrated.pop("approved", None)
        if "research_gate_passed" not in migrated and isinstance(
            legacy_value,
            bool,
        ):
            migrated["research_gate_passed"] = legacy_value
        return migrated

class StrategyFailureSummary(StrictBaseModel):
    total_trades: int
    failed_trades: int
    top_failure_types: dict[str, float]
    suggested_config_delta: dict[str, float]
    improvement_notes: list[str]

class StrategyConfig(StrictBaseModel):
    """Python Live Engine이 소비하는 최종 전략 설정"""
    schema_version: str
    code_version: str
    market_data_mode: Literal["simulation", "live"]
    run_id: str
    data_hash: str
    config_hash: str
    config_hash_scheme: Literal["resolved_config_v1", "file_bytes_v1"]
    generated_at: str
    target_stocks: list[str]
    entry_rules: StrategyEntryRules
    exit_rules: StrategyExitRules
    veto_rules: StrategyVetoRules
    position_sizing: StrategyPositionSizing
    wfo_summary: StrategyWFOSummary
    failure_analysis_summary: StrategyFailureSummary

    @classmethod
    def from_artifact(
        cls,
        payload: dict[str, Any],
        *,
        legacy_market_data_mode: Literal["simulation", "live"] = "simulation",
    ) -> "StrategyConfig":
        """구형 strategy artifact를 현재 schema로 정규화해 읽는다."""
        migrated = dict(payload)
        legacy_version = migrated.pop("version", None)
        migrated.setdefault("schema_version", "1.0.0")
        migrated.setdefault("config_hash_scheme", "file_bytes_v1")
        migrated.setdefault(
            "code_version",
            str(legacy_version) if legacy_version is not None else "unknown",
        )
        migrated.setdefault("market_data_mode", legacy_market_data_mode)
        return cls.model_validate(migrated)

    @classmethod
    def from_artifact_json(
        cls,
        payload: str,
        *,
        legacy_market_data_mode: Literal["simulation", "live"] = "simulation",
    ) -> "StrategyConfig":
        return cls.from_artifact(
            json.loads(payload),
            legacy_market_data_mode=legacy_market_data_mode,
        )


def research_gate_passed_from_artifact(
    payload: dict[str, Any],
) -> bool | None:
    """신규 및 구형 run artifact에서 Research gate 판정값을 읽는다."""
    for key in (
        "research_gate_passed",
        "deployment_approved",
        "approved",
    ):
        value = payload.get(key)
        if isinstance(value, bool):
            return value

    metrics = payload.get("metrics")
    if isinstance(metrics, dict):
        for key in ("research_gate_passed", "strategy_approved"):
            value = metrics.get(key)
            if isinstance(value, bool):
                return value
    return None


# ─── 설정 파일 스키마 (config.json → Pydantic) ─────────────────────────────────


class RiskScoreWeights(StrictBaseModel):
    """시장 리스크 스코어 가중치"""
    kospi_decline: float = 20.0
    kosdaq_decline: float = 15.0
    credit_overheat: float = 20.0
    foreign_selling: float = 15.0
    low_volume: float = 10.0
    put_call_ratio: float = 20.0


class IndicatorsConfig(StrictBaseModel):
    mfi_period: int = Field(default=14, gt=0)
    mfi_oversold: float = Field(default=25.0, ge=0, le=100)
    mfi_overbought: float = Field(default=75.0, ge=0, le=100)
    atr_period: int = Field(default=14, gt=0)
    adx_period: int = Field(default=14, gt=0)
    adx_trend_threshold: float = Field(default=25.0, ge=0)
    adx_sideways_threshold: float = Field(default=20.0, ge=0)
    ma_short_period: int = Field(default=5, gt=0)
    ma_long_period: int = Field(default=20, gt=0)

    @model_validator(mode="after")
    def validate_thresholds(self) -> IndicatorsConfig:
        if self.mfi_oversold >= self.mfi_overbought:
            raise ValueError("mfi_oversold must be less than mfi_overbought")
        if self.adx_sideways_threshold >= self.adx_trend_threshold:
            raise ValueError(
                "adx_sideways_threshold must be less than adx_trend_threshold"
            )
        if self.ma_short_period >= self.ma_long_period:
            raise ValueError("ma_short_period must be less than ma_long_period")
        return self


class WyckoffConfig(StrictBaseModel):
    consolidation_lookback: int = Field(default=20, gt=4)
    consolidation_atr_ratio: float = Field(default=0.5, gt=0)
    volume_spike_ratio: float = Field(default=2.0, gt=0)
    close_position_threshold: float = Field(default=0.3, gt=0, lt=1)
    trend_consecutive_count: int = Field(default=3, gt=0)
    volume_trend_ratio: float = Field(default=1.3, gt=0)
    min_confidence: float = Field(default=0.4, ge=0, le=1)


class CandlePatternsConfig(StrictBaseModel):
    volume_filter_lookback: int = Field(default=20, gt=0)


class MarketAnalysisConfig(StrictBaseModel):
    data_mode: Literal["simulation", "live"] = "simulation"
    analysis_interval_bars: int = Field(default=26, gt=0)
    institutional_lookback_days: int = Field(default=5, gt=0)
    program_trading_threshold: float = Field(default=0.30, ge=0)
    confidence_boost_on_program: float = Field(default=0.1, ge=0, le=1)
    credit_deposit_ratio_limit: float = Field(default=0.5, gt=0)
    sector_volume_surge_ratio: float = Field(default=1.5, gt=0)
    sector_mismatch_position_ratio: float = Field(default=0.5, gt=0, le=1)
    risk_score_weights: RiskScoreWeights = Field(default_factory=RiskScoreWeights)
    market_macro_risk_score_limit: float = Field(default=70.0, ge=0, le=100)
    sector_map: dict[str, str] = Field(default_factory=dict)
    kospi_proxy_codes: list[str] = Field(default_factory=list)
    kospi_decline_threshold: float = Field(default=-0.015, lt=0)
    kosdaq_decline_threshold: float = Field(default=-0.02, lt=0)
    low_volume_ratio: float = Field(default=0.6, gt=0)
    simulated_put_call_ratio_limit: float = Field(default=1.3, gt=0)


class BacktestConfig(StrictBaseModel):
    slippage_bps: float = Field(default=10.0, ge=0)
    commission_rate: float = Field(default=0.00015, ge=0)
    sell_tax_rate: float = Field(default=0.0, ge=0)
    initial_capital: float = Field(default=100_000_000.0, gt=0)
    max_position_size_ratio: float = Field(default=0.1, gt=0, le=1)
    stop_loss_atr_multiplier: float = Field(default=2.0, gt=0)
    take_profit_atr_multiplier: float = Field(default=3.0, gt=0)
    order_timeout_bars: int = Field(default=1, gt=0)
    max_holding_bars: int = Field(default=12, gt=0)
    allow_fractional_shares: bool = False
    allow_short_selling: bool = False
    annualization_periods: int = Field(default=6552, gt=0)


class WFOConfigSection(StrictBaseModel):
    in_sample_months: int = Field(default=6, gt=0)
    out_of_sample_months: int = Field(default=1, gt=0)
    in_sample_days: int | None = Field(default=None, gt=0)
    out_of_sample_days: int | None = Field(default=None, gt=0)
    min_trades_per_window: int = Field(default=10, gt=0)
    min_oos_windows: int = Field(default=3, ge=1)
    purge_bars: int = Field(default=0, ge=0)
    embargo_bars: int = Field(default=0, ge=0)
    parameter_grid: list[dict[str, float]] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_parameter_grid(self) -> WFOConfigSection:
        if (self.in_sample_days is None) != (self.out_of_sample_days is None):
            raise ValueError(
                "in_sample_days와 out_of_sample_days는 함께 설정해야 합니다"
            )
        for params in self.parameter_grid:
            if set(params) != {
                "stop_loss_atr_multiplier",
                "take_profit_atr_multiplier",
            }:
                raise ValueError("WFO parameter_grid contains unsupported keys")
            if any(value <= 0 for value in params.values()):
                raise ValueError("WFO parameter_grid values must be positive")
        return self


class FailureAnalysisConfig(StrictBaseModel):
    dominant_type_threshold: float = 0.40
    consecutive_loss_threshold: int = 3
    timing_mae_atr_threshold: float = 1.0
    risk_score_context_threshold: float = 50.0
    volatility_spike_atr_ratio: float = 2.0


class SampleDataConfig(StrictBaseModel):
    months: int = Field(default=10, ge=9)
    seed: int = 42
    bars_per_day: int = Field(default=26, gt=0)
    trading_days_per_month: int = Field(default=22, gt=0)
    base_prices: dict[str, float] = Field(default_factory=dict)
    default_base_price: float = Field(default=50_000, gt=0)
    min_base_volume: int = Field(default=500_000, gt=0)
    base_volume_range: int = Field(default=2_000_000, gt=0)


class DataSourceConfig(StrictBaseModel):
    """Research 입력 데이터의 출처 계약."""

    source: str = Field(default="SYNTHETIC_GENERATOR", min_length=1)
    adjustment: str = Field(default="none", min_length=1)
    manifest_path: str | None = None


class ValidationGateConfig(StrictBaseModel):
    """실제 데이터 Research gate의 추가 검증 기준."""

    monte_carlo_simulations: int = Field(default=200, ge=10, le=100_000)
    min_monte_carlo_score: float = Field(default=70.0, ge=0, le=100)


class OptimizationParameter(StrictBaseModel):
    type: Literal["int", "float", "categorical", "boolean"]
    low: int | float | None = None
    high: int | float | None = None
    step: int | float | None = None
    log: bool = False
    choices: list[str | int | float | bool] | None = None

    @model_validator(mode="after")
    def validate_definition(self) -> OptimizationParameter:
        if self.type in {"int", "float"}:
            if self.low is None or self.high is None:
                raise ValueError(f"{self.type} parameters require low and high")
            if self.low >= self.high:
                raise ValueError("optimization parameter low must be below high")
            if self.step is not None and self.step <= 0:
                raise ValueError("optimization parameter step must be positive")
            if self.log and self.step is not None:
                raise ValueError("log parameters cannot define step")
            if self.log and self.low <= 0:
                raise ValueError("log parameter low must be positive")
            if self.type == "int" and any(
                not isinstance(value, int) or isinstance(value, bool)
                for value in (self.low, self.high, self.step)
                if value is not None
            ):
                raise ValueError("int parameter bounds and step must be integers")
            if self.choices is not None:
                raise ValueError(f"{self.type} parameters cannot define choices")
        elif self.type == "categorical":
            if not self.choices or len(self.choices) < 2:
                raise ValueError(
                    "categorical parameters require at least two choices"
                )
            if any(
                value is not None
                for value in (self.low, self.high, self.step)
            ) or self.log:
                raise ValueError(
                    "categorical parameters cannot define bounds, step, or log"
                )
        else:
            if self.choices is not None or any(
                value is not None
                for value in (self.low, self.high, self.step)
            ) or self.log:
                raise ValueError(
                    "boolean parameters cannot define choices or numeric options"
                )
        return self


class OptimizationConfig(StrictBaseModel):
    search_space: dict[str, OptimizationParameter] = Field(min_length=1)


class StorageConfig(StrictBaseModel):
    backend: Literal["local"] = "local"


class ResearchConfig(StrictBaseModel):
    """config.json 로드 및 검증 — 전체 설정의 최상위 스키마"""
    execution_profile: Literal["simulation", "historical_real"] = "simulation"
    target_stocks: list[str] = Field(min_length=1)
    timeframe: str = "15m"
    data_dir: str = "data/raw"
    output_dir: str = "outputs"
    storage: StorageConfig = Field(default_factory=StorageConfig)
    data_source: DataSourceConfig = Field(default_factory=DataSourceConfig)
    validation_gate: ValidationGateConfig = Field(
        default_factory=ValidationGateConfig
    )
    indicators: IndicatorsConfig = Field(default_factory=IndicatorsConfig)
    wyckoff: WyckoffConfig = Field(default_factory=WyckoffConfig)
    candle_patterns: CandlePatternsConfig = Field(default_factory=CandlePatternsConfig)
    market_analysis: MarketAnalysisConfig = Field(default_factory=MarketAnalysisConfig)
    backtest: BacktestConfig = Field(default_factory=BacktestConfig)
    wfo: WFOConfigSection = Field(default_factory=WFOConfigSection)
    failure_analysis: FailureAnalysisConfig = Field(default_factory=FailureAnalysisConfig)
    sample_data: SampleDataConfig = Field(default_factory=SampleDataConfig)
    optimization: OptimizationConfig | None = None

    @model_validator(mode="after")
    def validate_stock_contract(self) -> ResearchConfig:
        if len(set(self.target_stocks)) != len(self.target_stocks):
            raise ValueError("target_stocks contains duplicates")
        missing_sectors = set(self.target_stocks) - set(
            self.market_analysis.sector_map
        )
        if missing_sectors:
            raise ValueError(
                f"sector_map is missing target stocks: {sorted(missing_sectors)}"
            )
        if (
            self.execution_profile == "historical_real"
            and self.data_source.source.upper().startswith("SYNTHETIC")
        ):
            raise ValueError(
                "historical_real profile cannot use a synthetic data source"
            )
        return self

    @classmethod
    def from_file(cls, path: str | Path) -> ResearchConfig:
        """JSON 설정 파일에서 로드 및 Pydantic 검증"""
        config_path = Path(path).resolve()
        if not config_path.exists():
            raise FileNotFoundError(f"설정 파일을 찾을 수 없습니다: {config_path}")
        data = _load_config_payload(config_path, seen=set())
        return cls(**data)


def _load_config_payload(
    path: Path,
    *,
    seen: set[Path],
) -> dict[str, Any]:
    resolved = path.resolve()
    if resolved in seen:
        raise ValueError(f"config extends 순환 참조가 있습니다: {resolved}")
    if not resolved.is_file():
        raise FileNotFoundError(f"설정 파일을 찾을 수 없습니다: {resolved}")

    payload = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Research config는 JSON object여야 합니다")
    extends = payload.pop("extends", None)
    if extends is None:
        return payload
    if not isinstance(extends, str) or not extends.strip():
        raise ValueError("config extends는 비어 있지 않은 문자열이어야 합니다")

    base_path = (resolved.parent / extends).resolve()
    base = _load_config_payload(base_path, seen={*seen, resolved})
    return _deep_merge(base, payload)


def _deep_merge(
    base: dict[str, Any],
    override: dict[str, Any],
) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged
