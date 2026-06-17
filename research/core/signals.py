"""
StockPulse Research Layer — 시그널 생성 모듈

차트 패턴 엔진과 시장 분석 엔진의 결과를 결합하여
최종 진입/청산 시그널을 생성합니다.

순수 함수로만 구성 — FSM 상태 전이는 backtest.py가 담당합니다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

import polars as pl

from schemas import (
    BacktestConfig,
    ChartPatternResult,
    Direction,
    MarketAnalysisConfig,
    MarketAnalysisResult,
    ResearchConfig,
    SignalEntry,
    WyckoffPhase,
)


# ─── 진입 조건 평가 ────────────────────────────────────────────────────────────


def evaluate_entry_conditions(
    bar: dict,
    bar_idx: int,
    stock_code: str,
    patterns: list[ChartPatternResult],
    market_result: MarketAnalysisResult,
    config: ResearchConfig,
) -> Optional[SignalEntry]:
    """
    하나의 봉에 대해 진입 조건 충족 여부를 평가합니다.

    AND 조건:
    1. 차트 패턴 엔진에서 유효한 패턴이 감지됨 (confidence >= wyckoff.min_confidence)
    2. 시장 분석 엔진에서 진입이 거부(veto)되지 않음
    3. ADX가 sideways_threshold 이상이거나, Wyckoff accumulation/distribution 국면
    4. MFI가 과매수/과매도 영역에서 적절한 방향의 신호

    Parameters
    ----------
    bar : dict — 현재 봉의 데이터 (indicator 컬럼 포함)
    bar_idx : int — 현재 봉 인덱스
    stock_code : str — 종목 코드
    patterns : list[ChartPatternResult] — 차트 패턴 엔진 출력
    market_result : MarketAnalysisResult — 시장 분석 엔진 출력
    config : ResearchConfig — 설정

    Returns
    -------
    Optional[SignalEntry] — 진입 시그널 또는 None
    """
    # 시장 분석 거부 시 진입 불가
    if market_result.is_vetoed:
        return None

    # 유효 패턴 필터링: min_confidence 이상
    valid_patterns = [
        p for p in patterns
        if p.confidence >= config.wyckoff.min_confidence
        and p.wyckoff_phase != WyckoffPhase.UNKNOWN
    ]

    if not valid_patterns:
        return None

    # 가장 높은 신뢰도 패턴 선택
    best_pattern = max(valid_patterns, key=lambda p: p.confidence)
    if (
        best_pattern.direction == Direction.BEARISH
        and not config.backtest.allow_short_selling
    ):
        return None

    # ADX 필터: 횡보 구간에서는 Wyckoff accumulation/distribution만 허용
    adx_val = bar.get("adx")
    if adx_val is not None and adx_val < config.indicators.adx_sideways_threshold:
        if best_pattern.wyckoff_phase not in (
            WyckoffPhase.ACCUMULATION,
            WyckoffPhase.DISTRIBUTION,
        ):
            return None

    # MFI 방향 필터
    mfi_val = bar.get("mfi")
    if mfi_val is not None:
        if best_pattern.direction == Direction.BULLISH:
            # 매수 시그널: MFI가 과매수 영역이면 진입 보류
            if mfi_val > config.indicators.mfi_overbought:
                return None
        elif best_pattern.direction == Direction.BEARISH:
            # 매도 시그널: MFI가 과매도 영역이면 진입 보류
            if mfi_val < config.indicators.mfi_oversold:
                return None

    # 시그널 강도 계산
    signal_strength = _compute_signal_strength(
        best_pattern, market_result, bar, config
    )

    # 포지션 크기 결정
    position_size_ratio = config.backtest.max_position_size_ratio

    # 섹터 비부합 시 포지션 50% 제한
    stock_sector = config.market_analysis.sector_map.get(stock_code, "기타")
    if stock_sector not in market_result.leading_sectors:
        position_size_ratio *= config.market_analysis.sector_mismatch_position_ratio

    # 프로그램 매매 우위 시 신뢰도 임계값 상향
    if market_result.simulated_program_trading_dominant:
        if best_pattern.confidence < (
            config.wyckoff.min_confidence
            + config.market_analysis.confidence_boost_on_program
        ):
            return None

    # ATR 기반 손절/익절가 계산
    atr = bar.get("atr", 0)
    if atr is None or atr <= 0:
        return None

    entry_price = bar["close"]
    bt_cfg = config.backtest

    if best_pattern.direction == Direction.BULLISH:
        stop_loss = entry_price - atr * bt_cfg.stop_loss_atr_multiplier
        take_profit = entry_price + atr * bt_cfg.take_profit_atr_multiplier
    else:
        stop_loss = entry_price + atr * bt_cfg.stop_loss_atr_multiplier
        take_profit = entry_price - atr * bt_cfg.take_profit_atr_multiplier

    return SignalEntry(
        stock_code=stock_code,
        direction=best_pattern.direction,
        entry_price=entry_price,
        stop_loss_price=stop_loss,
        take_profit_price=take_profit,
        signal_strength=signal_strength,
        timestamp=bar["timestamp"],
        pattern_name=best_pattern.pattern_name,
        wyckoff_phase=best_pattern.wyckoff_phase,
        market_risk_score=market_result.risk_score,
        position_size_ratio=position_size_ratio,
    )


# ─── 청산 조건 평가 ────────────────────────────────────────────────────────────


def evaluate_exit_conditions(
    bar: dict,
    position: dict,
    config: ResearchConfig,
) -> Optional[str]:
    """
    현재 봉과 보유 포지션 정보를 기반으로 청산 조건을 확인합니다.

    Parameters
    ----------
    bar : dict — 현재 봉 데이터 (high, low, close, mfi, atr 포함)
    position : dict — 보유 포지션 정보
        - direction: Direction
        - entry_price: float
        - stop_loss: float
        - take_profit: float
        - entry_bar_idx: int
        - signal_strength: float
    config : ResearchConfig — 설정

    Returns
    -------
    Optional[str] — 청산 사유 문자열 또는 None(보유 유지)
    """
    direction = position["direction"]
    stop_loss = position["stop_loss"]
    take_profit = position["take_profit"]
    entry_bar_idx = position["entry_bar_idx"]
    current_bar_idx = bar.get("bar_idx", 0)

    high = bar["high"]
    low = bar["low"]
    close = bar["close"]
    mfi = bar.get("mfi")

    # 1. 손절 체크 (ATR 기반)
    if direction == Direction.BULLISH:
        if low <= stop_loss:
            return "stop_loss_atr"
    else:
        if high >= stop_loss:
            return "stop_loss_atr"

    # 2. 익절 체크
    if direction == Direction.BULLISH:
        if high >= take_profit:
            return "take_profit"
    else:
        if low <= take_profit:
            return "take_profit"

    # 3. MFI 반전 시그널
    if mfi is not None:
        if direction == Direction.BULLISH and mfi >= config.indicators.mfi_overbought:
            return "mfi_overbought_exit"
        elif direction == Direction.BEARISH and mfi <= config.indicators.mfi_oversold:
            return "mfi_oversold_exit"

    # 4. 최대 보유 기간
    bars_held = current_bar_idx - entry_bar_idx
    if bars_held >= config.backtest.max_holding_bars:
        return "max_holding_period"

    # 5. MA 데드크로스/골든크로스 반전
    ma_cross = bar.get("ma_cross", 0)
    if direction == Direction.BULLISH and ma_cross == -1:
        return "ma_dead_cross"
    elif direction == Direction.BEARISH and ma_cross == 1:
        return "ma_golden_cross"

    return None


# ─── 보조 함수 ─────────────────────────────────────────────────────────────────


def _compute_signal_strength(
    pattern: ChartPatternResult,
    market: MarketAnalysisResult,
    bar: dict,
    config: ResearchConfig,
) -> float:
    """시그널 강도를 0.0 ~ 1.0 범위로 계산합니다."""
    score = 0.0
    weights_total = 0.0

    # 패턴 신뢰도 (가중치 40%)
    score += pattern.confidence * 0.4
    weights_total += 0.4

    # 시장 리스크 역수 (가중치 20%)
    risk_factor = 1.0 - (market.risk_score / 100.0)
    score += max(0.0, risk_factor) * 0.2
    weights_total += 0.2

    # MFI 극단값 (가중치 20%)
    mfi = bar.get("mfi")
    if mfi is not None:
        if pattern.direction == Direction.BULLISH:
            # MFI가 낮을수록 매수 강도 높음
            mfi_score = max(0.0, (config.indicators.mfi_overbought - mfi) / 100.0)
        else:
            # MFI가 높을수록 매도 강도 높음
            mfi_score = max(0.0, (mfi - config.indicators.mfi_oversold) / 100.0)
        score += min(1.0, mfi_score) * 0.2
    weights_total += 0.2

    # 거래량 비율 (가중치 20%)
    vol_ratio = bar.get("vol_ratio")
    if vol_ratio is not None:
        vol_score = min(1.0, vol_ratio / 3.0)  # 3배 이상이면 만점
        score += vol_score * 0.2
    weights_total += 0.2

    return min(1.0, score / weights_total * weights_total) if weights_total > 0 else 0.0


