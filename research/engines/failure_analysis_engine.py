"""
StockPulse Research Layer — Failure Analysis Engine

손실 거래를 구조적으로 분류하고 파라미터 개선 방안을 자동으로 제안합니다.

주요 기능:
  1. 6가지 실패 유형 분류 (classify_failure)
  2. 우세 실패 유형에 따른 파라미터 개선 제안 (suggest_improvements)
  3. 연속 손실 패턴 탐지 (detect_loss_streaks)

Classification priority:
  Market Context > Volatility Spike > Pattern > Timing > Sector Rotation > False Breakout
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any

import polars as pl

from schemas import (
    Direction,
    FailedTrade,
    FailureReport,
    FailureType,
    ResearchConfig,
    TradeRecord,
    WyckoffPhase,
)

logger = logging.getLogger(__name__)


class FailureAnalysisEngine:
    """손실 거래를 구조적으로 분류하고 파라미터 개선을 자동 제안하는 엔진.

    Parameters
    ----------
    config : ResearchConfig
        전체 리서치 설정. ``failure_analysis``, ``backtest``, ``wyckoff``,
        ``market_analysis`` 하위 섹션의 임계값들을 사용합니다.
    """

    # ── Wyckoff phase → 가격 방향 매핑 ──────────────────────────────────
    _PHASE_EXPECTED_DIRECTION: dict[WyckoffPhase, Direction] = {
        WyckoffPhase.ACCUMULATION: Direction.BULLISH,
        WyckoffPhase.MARKUP: Direction.BULLISH,
        WyckoffPhase.DISTRIBUTION: Direction.BEARISH,
        WyckoffPhase.MARKDOWN: Direction.BEARISH,
    }

    def __init__(self, config: ResearchConfig) -> None:
        self._config = config
        self._fa = config.failure_analysis
        self._bt = config.backtest
        self._wyckoff = config.wyckoff
        self._market = config.market_analysis

    # ═══════════════════════════════════════════════════════════════════════
    #  Public API
    # ═══════════════════════════════════════════════════════════════════════

    def analyze(
        self,
        trades: list[TradeRecord],
        price_data: dict[str, pl.DataFrame],
    ) -> FailureReport:
        """모든 거래 기록을 분석하여 FailureReport 를 생성합니다.

        Parameters
        ----------
        trades : list[TradeRecord]
            백테스트에서 생성된 전체 거래 기록 목록.
        price_data : dict[str, pl.DataFrame]
            종목코드 → 지표 컬럼이 포함된 Polars DataFrame 매핑.
            DataFrame 에는 ``timestamp``, ``close``, ``high``, ``low``,
            ``volume``, ``atr`` 컬럼이 포함되어 있어야 합니다.

        Returns
        -------
        FailureReport
            분류 결과, 연속 손실 패턴, 개선 제안을 포함한 종합 보고서.
        """
        total_trades = len(trades)
        if total_trades == 0:
            logger.warning("분석할 거래 기록이 없습니다.")
            return FailureReport(
                total_trades=0,
                failed_trades=0,
            )

        # 1. 손실 거래만 필터링
        losing_trades = [t for t in trades if t.pnl < 0]
        failed_count = len(losing_trades)

        # 2. 각 손실 거래 분류
        failed_details: list[FailedTrade] = []
        for trade in losing_trades:
            df = price_data.get(trade.stock_code)
            failure_type, detail = self.classify_failure(trade, df)
            failed_details.append(
                FailedTrade(
                    trade=trade,
                    failure_type=failure_type,
                    failure_detail=detail,
                )
            )

        # 3. 유형별 집계
        type_counter: Counter[str] = Counter()
        for fd in failed_details:
            type_counter[fd.failure_type.value] += 1

        failure_type_counts: dict[str, int] = dict(type_counter)
        failure_type_ratios: dict[str, float] = {
            k: v / failed_count if failed_count > 0 else 0.0
            for k, v in failure_type_counts.items()
        }

        # 4. 연속 손실 패턴 탐지
        consecutive_streaks = self.detect_loss_streaks(trades)

        # 5. 파라미터 개선 제안
        suggested_delta, improvement_notes = self.suggest_improvements(
            failure_type_ratios
        )

        report = FailureReport(
            total_trades=total_trades,
            failed_trades=failed_count,
            failure_type_counts=failure_type_counts,
            failure_type_ratios=failure_type_ratios,
            failed_trade_details=failed_details,
            consecutive_loss_streaks=consecutive_streaks,
            suggested_config_delta=suggested_delta,
            improvement_notes=improvement_notes,
        )

        logger.info(
            "실패 분석 완료: 총 %d건 / 손실 %d건 / 제안 %d건",
            total_trades,
            failed_count,
            len(improvement_notes),
        )
        return report

    # ═══════════════════════════════════════════════════════════════════════
    #  Failure Type Classification
    # ═══════════════════════════════════════════════════════════════════════

    def classify_failure(
        self,
        trade: TradeRecord,
        price_df: pl.DataFrame | None,
    ) -> tuple[FailureType, str]:
        """손실 거래를 우선순위에 따라 실패 유형으로 분류합니다.

        분류 우선순위:
            Market Context → Volatility Spike → Pattern → Timing
            → Sector Rotation → False Breakout

        Parameters
        ----------
        trade : TradeRecord
            단일 손실 거래 기록.
        price_df : pl.DataFrame | None
            해당 종목의 가격/지표 DataFrame (없으면 제한된 분류만 수행).

        Returns
        -------
        tuple[FailureType, str]
            (실패 유형 Enum, 상세 설명 문자열)
        """
        # ── 1) Market Context Failure (최고 우선순위) ──────────────────
        if self._is_market_context_failure(trade):
            return (
                FailureType.MARKET_CONTEXT_FAILURE,
                f"진입 시 market_risk_score={trade.market_risk_score:.1f} "
                f"(임계값={self._fa.risk_score_context_threshold}). "
                f"시장 환경이 불리했습니다.",
            )

        # ── 2) Volatility Spike Failure ───────────────────────────────
        vol_result = self._is_volatility_spike_failure(trade, price_df)
        if vol_result is not None:
            return (
                FailureType.VOLATILITY_SPIKE_FAILURE,
                vol_result,
            )

        # ── 3) Pattern Failure ────────────────────────────────────────
        pattern_result = self._is_pattern_failure(trade, price_df)
        if pattern_result is not None:
            return (
                FailureType.PATTERN_FAILURE,
                pattern_result,
            )

        # ── 4) Timing Failure ─────────────────────────────────────────
        timing_result = self._is_timing_failure(trade, price_df)
        if timing_result is not None:
            return (
                FailureType.TIMING_FAILURE,
                timing_result,
            )

        # ── 5) Sector Rotation Failure ────────────────────────────────
        sector_result = self._is_sector_rotation_failure(trade, price_df)
        if sector_result is not None:
            return (
                FailureType.SECTOR_ROTATION_FAILURE,
                sector_result,
            )

        # ── 6) False Breakout Failure (최저 우선순위 / 기본값) ─────────
        return (
            FailureType.FALSE_BREAKOUT_FAILURE,
            self._describe_false_breakout(trade),
        )

    # ── Private classification helpers ─────────────────────────────────

    def _is_market_context_failure(self, trade: TradeRecord) -> bool:
        """market_risk_score 가 임계값 이상이면 시장 환경 실패로 판단."""
        return trade.market_risk_score >= self._fa.risk_score_context_threshold

    def _is_volatility_spike_failure(
        self, trade: TradeRecord, price_df: pl.DataFrame | None
    ) -> str | None:
        """진입 직후 ATR 이 2x+ 확장되었는지 확인.

        Returns
        -------
        str | None
            실패 설명 문자열 (해당 없으면 ``None``).
        """
        if price_df is None or "atr" not in price_df.columns:
            return None

        entry_bars = self._get_bars_after_entry(price_df, trade)
        if entry_bars is None or entry_bars.height == 0:
            return None

        entry_atr = trade.atr_at_entry
        if entry_atr <= 0:
            return None

        # 진입 직후 바들의 ATR 최대값 확인
        max_atr_after = entry_bars["atr"].max()
        if max_atr_after is None:
            return None

        ratio = max_atr_after / entry_atr
        if ratio >= self._fa.volatility_spike_atr_ratio:
            return (
                f"진입 후 ATR 급등: {entry_atr:.4f} → {max_atr_after:.4f} "
                f"(비율={ratio:.2f}x, 임계값={self._fa.volatility_spike_atr_ratio}x). "
                f"스탑로스가 무효화되었습니다."
            )
        return None

    def _is_pattern_failure(
        self, trade: TradeRecord, price_df: pl.DataFrame | None
    ) -> str | None:
        """Wyckoff phase 가 실제 후속 가격 방향과 불일치하는지 확인.

        Returns
        -------
        str | None
            실패 설명 문자열 (해당 없으면 ``None``).
        """
        expected_dir = self._PHASE_EXPECTED_DIRECTION.get(trade.wyckoff_phase)
        if expected_dir is None:
            # UNKNOWN phase — 패턴 자체가 불분명
            return (
                f"Wyckoff 국면=UNKNOWN. 패턴 신뢰도가 부족한 상태에서 진입했습니다."
            )

        # 실제 가격 방향 결정
        actual_direction = self._infer_price_direction_after_entry(trade, price_df)
        if actual_direction != expected_dir:
            return (
                f"Wyckoff 국면={trade.wyckoff_phase.value} → "
                f"기대 방향={expected_dir.value}, 실제 방향={actual_direction.value}. "
                f"패턴 판단이 잘못되었습니다."
            )
        return None

    def _is_timing_failure(
        self, trade: TradeRecord, price_df: pl.DataFrame | None
    ) -> str | None:
        """방향은 맞았지만 진입이 너무 빠르거나 늦었는지 확인.

        MAE > timing_mae_atr_threshold × ATR 이면서 결국 가격이
        시그널 방향으로 움직인 경우.

        Returns
        -------
        str | None
            실패 설명 문자열 (해당 없으면 ``None``).
        """
        if trade.atr_at_entry <= 0:
            return None

        mae_threshold = self._fa.timing_mae_atr_threshold * trade.atr_at_entry

        if trade.max_adverse_excursion <= mae_threshold:
            return None

        # 결국 가격이 시그널 방향으로 움직였는지 확인
        eventual_direction = self._infer_price_direction_after_entry(trade, price_df)
        if eventual_direction == trade.direction:
            return (
                f"방향({trade.direction.value})은 적중했으나 "
                f"MAE={trade.max_adverse_excursion:.4f} > "
                f"{self._fa.timing_mae_atr_threshold}×ATR={mae_threshold:.4f}. "
                f"진입 타이밍이 적절하지 않았습니다."
            )
        return None

    def _is_sector_rotation_failure(
        self, trade: TradeRecord, price_df: pl.DataFrame | None
    ) -> str | None:
        """보유 기간 내 거래량이 50%+ 감소했는지 확인 (섹터 모멘텀 이탈 시뮬레이션).

        Returns
        -------
        str | None
            실패 설명 문자열 (해당 없으면 ``None``).
        """
        if price_df is None or "volume" not in price_df.columns:
            return None

        holding_bars = self._get_holding_bars(price_df, trade)
        if holding_bars is None or holding_bars.height < 2:
            return None

        first_volume = holding_bars["volume"][0]
        if first_volume is None or first_volume <= 0:
            return None

        # 보유 기간 내 최소 거래량 확인
        min_volume = holding_bars["volume"].min()
        if min_volume is None:
            return None

        drop_ratio = 1.0 - (min_volume / first_volume)
        if drop_ratio > 0.5:
            return (
                f"보유 기간 중 거래량이 {drop_ratio:.0%} 감소 "
                f"({first_volume:,} → {min_volume:,}). "
                f"섹터 모멘텀이 이탈한 것으로 판단됩니다."
            )
        return None

    def _describe_false_breakout(self, trade: TradeRecord) -> str:
        """False breakout 에 대한 기본 설명 문자열을 생성합니다."""
        return (
            f"진입가={trade.entry_price:.2f}, 청산가={trade.exit_price:.2f}. "
            f"지지/저항 근처 진입 후 돌파 실패 (패턴={trade.pattern_name})."
        )

    # ═══════════════════════════════════════════════════════════════════════
    #  Parameter Improvement Suggestions
    # ═══════════════════════════════════════════════════════════════════════

    def suggest_improvements(
        self,
        failure_type_ratios: dict[str, float],
    ) -> tuple[dict[str, float], list[str]]:
        """우세 실패 유형(≥ dominant_type_threshold)에 대한 파라미터 개선을 제안합니다.

        Parameters
        ----------
        failure_type_ratios : dict[str, float]
            실패 유형별 비율 (예: ``{"pattern_failure": 0.45, ...}``).

        Returns
        -------
        tuple[dict[str, float], list[str]]
            (설정 델타 딕셔너리, 사람이 읽을 수 있는 개선 노트 목록)
        """
        threshold = self._fa.dominant_type_threshold
        delta: dict[str, float] = {}
        notes: list[str] = []

        for ftype_value, ratio in failure_type_ratios.items():
            if ratio < threshold:
                continue

            try:
                ftype = FailureType(ftype_value)
            except ValueError:
                logger.warning("알 수 없는 실패 유형: %s", ftype_value)
                continue

            if ftype == FailureType.PATTERN_FAILURE:
                current = self._wyckoff.min_confidence
                suggested = current + 0.05
                delta["wyckoff_min_confidence"] = suggested
                notes.append(
                    f"PATTERN_FAILURE 비율 {ratio:.0%} ≥ {threshold:.0%}: "
                    f"wyckoff.min_confidence 를 {current:.2f} → {suggested:.2f} 로 "
                    f"상향 권고."
                )

            elif ftype == FailureType.TIMING_FAILURE:
                delta["confirmation_bar_wait"] = 1.0
                notes.append(
                    f"TIMING_FAILURE 비율 {ratio:.0%} ≥ {threshold:.0%}: "
                    f"진입 전 확인 봉(confirmation bar wait) 추가를 권고합니다."
                )

            elif ftype == FailureType.MARKET_CONTEXT_FAILURE:
                current = self._market.market_macro_risk_score_limit
                suggested = current - 5.0
                delta["market_macro_risk_score_limit"] = suggested
                notes.append(
                    f"MARKET_CONTEXT_FAILURE 비율 {ratio:.0%} ≥ {threshold:.0%}: "
                    f"market_analysis.market_macro_risk_score_limit 를 "
                    f"{current:.1f} → {suggested:.1f} 로 하향 권고."
                )

            elif ftype == FailureType.VOLATILITY_SPIKE_FAILURE:
                current = self._bt.stop_loss_atr_multiplier
                suggested = current + 0.5
                delta["stop_loss_atr_multiplier"] = suggested
                notes.append(
                    f"VOLATILITY_SPIKE_FAILURE 비율 {ratio:.0%} ≥ {threshold:.0%}: "
                    f"backtest.stop_loss_atr_multiplier 를 "
                    f"{current:.1f} → {suggested:.1f} 로 상향 권고."
                )

            elif ftype == FailureType.FALSE_BREAKOUT_FAILURE:
                delta["pivot_min_touches"] = 1.0
                notes.append(
                    f"FALSE_BREAKOUT_FAILURE 비율 {ratio:.0%} ≥ {threshold:.0%}: "
                    f"피봇 최소 터치 횟수(pivot min_touches)를 +1 증가 권고."
                )

            elif ftype == FailureType.SECTOR_ROTATION_FAILURE:
                # 섹터 로테이션은 별도의 자동 제안 규칙이 정의되어 있지 않음
                notes.append(
                    f"SECTOR_ROTATION_FAILURE 비율 {ratio:.0%} ≥ {threshold:.0%}: "
                    f"섹터 모멘텀 필터 강화를 수동으로 검토하시기 바랍니다."
                )

        return delta, notes

    # ═══════════════════════════════════════════════════════════════════════
    #  Consecutive Loss Streak Detection
    # ═══════════════════════════════════════════════════════════════════════

    def detect_loss_streaks(
        self,
        trades: list[TradeRecord],
    ) -> list[dict[str, Any]]:
        """연속 손실 시퀀스를 탐지하고 공통 시장 조건을 분석합니다.

        Parameters
        ----------
        trades : list[TradeRecord]
            시간순으로 정렬된 전체 거래 기록.

        Returns
        -------
        list[dict[str, Any]]
            각 연속 손실 구간에 대한 요약 딕셔너리 목록::

                {
                    "start_time": datetime,
                    "end_time": datetime,
                    "streak_length": int,
                    "total_loss": float,
                    "avg_market_risk_score": float,
                    "common_wyckoff_phases": list[str],
                    "common_patterns": list[str],
                    "avg_signal_strength": float,
                }
        """
        min_streak = self._fa.consecutive_loss_threshold

        # 시간순 정렬
        sorted_trades = sorted(trades, key=lambda t: t.entry_time)

        streaks: list[dict[str, Any]] = []
        current_streak: list[TradeRecord] = []

        for trade in sorted_trades:
            if trade.pnl < 0:
                current_streak.append(trade)
            else:
                if len(current_streak) >= min_streak:
                    streaks.append(self._summarize_streak(current_streak))
                current_streak = []

        # 마지막 streak 처리
        if len(current_streak) >= min_streak:
            streaks.append(self._summarize_streak(current_streak))

        if streaks:
            logger.info(
                "연속 손실 구간 %d개 탐지 (임계 길이=%d)",
                len(streaks),
                min_streak,
            )

        return streaks

    # ═══════════════════════════════════════════════════════════════════════
    #  Private Helpers
    # ═══════════════════════════════════════════════════════════════════════

    def _summarize_streak(
        self, streak_trades: list[TradeRecord]
    ) -> dict[str, Any]:
        """연속 손실 구간을 요약 딕셔너리로 변환합니다.

        Parameters
        ----------
        streak_trades : list[TradeRecord]
            연속 손실에 해당하는 거래 목록 (시간순 정렬 가정).

        Returns
        -------
        dict[str, Any]
            구간 요약 정보.
        """
        total_loss = sum(t.pnl for t in streak_trades)
        avg_risk = (
            sum(t.market_risk_score for t in streak_trades) / len(streak_trades)
        )
        avg_signal = (
            sum(t.signal_strength for t in streak_trades) / len(streak_trades)
        )

        # 공통 Wyckoff 국면 (빈도순)
        phase_counter: Counter[str] = Counter(
            t.wyckoff_phase.value for t in streak_trades
        )
        common_phases = [
            phase for phase, _ in phase_counter.most_common()
        ]

        # 공통 패턴 (빈도순)
        pattern_counter: Counter[str] = Counter(
            t.pattern_name for t in streak_trades
        )
        common_patterns = [
            pattern for pattern, _ in pattern_counter.most_common()
        ]

        return {
            "start_time": streak_trades[0].entry_time.isoformat(),
            "end_time": streak_trades[-1].exit_time.isoformat(),
            "streak_length": len(streak_trades),
            "total_loss": round(total_loss, 2),
            "avg_market_risk_score": round(avg_risk, 2),
            "common_wyckoff_phases": common_phases,
            "common_patterns": common_patterns,
            "avg_signal_strength": round(avg_signal, 4),
        }

    def _get_bars_after_entry(
        self, price_df: pl.DataFrame, trade: TradeRecord
    ) -> pl.DataFrame | None:
        """진입 시점 이후의 바 데이터를 추출합니다.

        Parameters
        ----------
        price_df : pl.DataFrame
            종목 가격 데이터 (``timestamp`` 컬럼 필수).
        trade : TradeRecord
            거래 기록.

        Returns
        -------
        pl.DataFrame | None
            진입 시점 이후, 청산 시점까지의 바 데이터.
        """
        if "timestamp" not in price_df.columns:
            return None

        return price_df.filter(
            (pl.col("timestamp") >= trade.entry_time)
            & (pl.col("timestamp") <= trade.exit_time)
        )

    def _get_holding_bars(
        self, price_df: pl.DataFrame, trade: TradeRecord
    ) -> pl.DataFrame | None:
        """보유 기간에 해당하는 바 데이터를 추출합니다.

        ``_get_bars_after_entry`` 와 동일한 로직이지만, 의미적 명확성을 위해
        별도 메서드로 분리합니다.

        Parameters
        ----------
        price_df : pl.DataFrame
            종목 가격 데이터 (``timestamp`` 컬럼 필수).
        trade : TradeRecord
            거래 기록.

        Returns
        -------
        pl.DataFrame | None
            보유 기간 동안의 바 데이터.
        """
        return self._get_bars_after_entry(price_df, trade)

    def _infer_price_direction_after_entry(
        self, trade: TradeRecord, price_df: pl.DataFrame | None
    ) -> Direction:
        """진입 이후 실제 가격 방향을 추론합니다.

        가격 데이터가 있으면 진입 후 고/저점을 분석하고,
        없으면 진입가 대비 청산가로 단순 판단합니다.

        Parameters
        ----------
        trade : TradeRecord
            거래 기록.
        price_df : pl.DataFrame | None
            종목 가격 데이터.

        Returns
        -------
        Direction
            BULLISH / BEARISH / NEUTRAL
        """
        if price_df is not None and "close" in price_df.columns:
            holding_bars = self._get_holding_bars(price_df, trade)
            if holding_bars is not None and holding_bars.height > 1:
                # 보유 기간의 마지막 종가와 첫 종가 비교
                first_close = holding_bars["close"][0]
                last_close = holding_bars["close"][-1]
                if first_close is not None and last_close is not None:
                    if last_close > first_close:
                        return Direction.BULLISH
                    elif last_close < first_close:
                        return Direction.BEARISH
                    else:
                        return Direction.NEUTRAL

        # 가격 데이터 부재 시 진입/청산가 기반 판단
        if trade.exit_price > trade.entry_price:
            return Direction.BULLISH
        elif trade.exit_price < trade.entry_price:
            return Direction.BEARISH
        return Direction.NEUTRAL
