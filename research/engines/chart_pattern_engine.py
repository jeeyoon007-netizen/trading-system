"""
StockPulse Research Layer — 차트 패턴 분석 엔진 (Chart Pattern Engine)

Wyckoff 국면 탐지, 캔들 패턴 인식, 가격 구조 패턴 분석을 수행합니다.
Polars 네이티브 연산만 사용하며 모든 파라미터는 ResearchConfig에서 로드합니다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

import polars as pl

from schemas import (
    ChartPatternResult,
    Direction,
    ResearchConfig,
    WyckoffPhase,
)

logger = logging.getLogger(__name__)


# ─── 내부 데이터 클래스 ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _WyckoffDetection:
    """Wyckoff 국면 탐지 내부 결과."""
    phase: WyckoffPhase
    confidence: float
    detail: str


@dataclass(frozen=True)
class _CandlePattern:
    """개별 캔들 패턴 탐지 내부 결과."""
    pattern_name: str
    confidence: float
    direction: Direction
    bar_index: int


@dataclass(frozen=True)
class _PriceStructurePattern:
    """가격 구조 패턴 탐지 내부 결과."""
    pattern_name: str
    confidence: float
    direction: Direction
    bar_index: int
    support: Optional[float] = None
    resistance: Optional[float] = None


# ─── 메인 엔진 ──────────────────────────────────────────────────────────────────


class ChartPatternEngine:
    """
    차트 패턴 분석 엔진.

    Wyckoff 시장 국면, 캔들스틱 패턴, 가격 구조 패턴을 통합 분석하여
    ``ChartPatternResult`` 리스트를 반환합니다.

    Parameters
    ----------
    config : ResearchConfig
        ``config.json`` 에서 로드된 전체 설정 객체.
    """

    def __init__(self, config: ResearchConfig) -> None:
        self._config = config
        self._wyckoff_cfg = config.wyckoff
        self._candle_cfg = config.candle_patterns
        self._indicator_cfg = config.indicators

    # ────────────────────────────────────────────────────────────────────────
    # 공개 API
    # ────────────────────────────────────────────────────────────────────────

    def analyze(
        self,
        df: pl.DataFrame,
        stock_code: str,
    ) -> list[ChartPatternResult]:
        """
        주어진 DataFrame 에 대해 전체 차트 패턴 분석을 수행합니다.

        Parameters
        ----------
        df : pl.DataFrame
            필수 컬럼: timestamp, open, high, low, close, volume,
            atr, mfi, adx, plus_di, minus_di,
            ma_short, ma_long, ma_cross,
            vol_ma, vol_ratio, is_up_bar,
            support_level, resistance_level
        stock_code : str
            종목 코드 (로깅/식별용).

        Returns
        -------
        list[ChartPatternResult]
            탐지된 모든 패턴의 결과 리스트.
        """
        if df.height == 0:
            logger.warning("[%s] 빈 DataFrame — 분석 스킵", stock_code)
            return []

        results: list[ChartPatternResult] = []

        # 2) 캔들 패턴 탐지
        candle_patterns = self.detect_candle_patterns(df)
        logger.info(
            "[%s] 캔들 패턴 %d개 탐지",
            stock_code,
            len(candle_patterns),
        )

        # 3) 가격 구조 패턴 탐지
        price_structures = self.detect_price_structures(df)
        logger.info(
            "[%s] 가격 구조 패턴 %d개 탐지",
            stock_code,
            len(price_structures),
        )

        for cp in candle_patterns:
            current_row = df.row(cp.bar_index, named=True)
            sub_df = df.slice(0, cp.bar_index + 1)
            wyckoff = self.detect_wyckoff_phase(sub_df)
            
            results.append(
                ChartPatternResult(
                    pattern_name=cp.pattern_name,
                    confidence=cp.confidence,
                    start_bar_index=cp.bar_index,
                    direction=cp.direction,
                    wyckoff_phase=wyckoff.phase,
                    support_level=current_row.get("support_level"),
                    resistance_level=current_row.get("resistance_level"),
                    adx_value=current_row.get("adx"),
                    mfi_value=current_row.get("mfi"),
                )
            )

        for ps in price_structures:
            current_row = df.row(ps.bar_index, named=True)
            sub_df = df.slice(0, ps.bar_index + 1)
            wyckoff = self.detect_wyckoff_phase(sub_df)
            
            results.append(
                ChartPatternResult(
                    pattern_name=ps.pattern_name,
                    confidence=ps.confidence,
                    start_bar_index=ps.bar_index,
                    direction=ps.direction,
                    wyckoff_phase=wyckoff.phase,
                    support_level=ps.support if ps.support is not None else current_row.get("support_level"),
                    resistance_level=ps.resistance if ps.resistance is not None else current_row.get("resistance_level"),
                    adx_value=current_row.get("adx"),
                    mfi_value=current_row.get("mfi"),
                )
            )

        results.sort(key=lambda item: (item.start_bar_index, item.pattern_name))
        logger.info("[%s] 최종 패턴 결과 %d건", stock_code, len(results))
        return results

    # ────────────────────────────────────────────────────────────────────────
    # Wyckoff 국면 탐지
    # ────────────────────────────────────────────────────────────────────────

    def detect_wyckoff_phase(self, df: pl.DataFrame) -> _WyckoffDetection:
        """
        Wyckoff 시장 국면을 탐지합니다.

        탐지 로직
        ---------
        - **Accumulation**: lookback 구간 가격 레인지가 ATR × consolidation_atr_ratio 이내,
          거래량 스파이크 ≥ volume_spike_ratio × 평균거래량이면서
          종가가 상위 close_position_threshold 에 위치하면 Spring 시그널.
        - **Markup**: Higher High + Higher Low 가 trend_consecutive_count 회 이상 연속,
          양봉 평균 거래량 ≥ volume_trend_ratio × 음봉 평균 거래량.
        - **Distribution**: Accumulation의 반전 (저항선 부근),
          고거래량 음봉이 저항 근처에서 출현, Upthrust 패턴.
        - **Markdown**: Lower High + Lower Low 가 trend_consecutive_count 회 이상 연속,
          음봉 거래량 우세.

        Parameters
        ----------
        df : pl.DataFrame
            지표가 계산된 OHLCV DataFrame.

        Returns
        -------
        _WyckoffDetection
            탐지된 국면, 신뢰도, 상세 설명.
        """
        cfg = self._wyckoff_cfg
        lookback = cfg.consolidation_lookback
        n = df.height

        if n < lookback:
            return _WyckoffDetection(WyckoffPhase.UNKNOWN, 0.0, "데이터 부족")

        # 분석 윈도우 슬라이스
        window = df.slice(n - lookback, lookback)

        highs = window["high"].to_list()
        lows = window["low"].to_list()
        closes = window["close"].to_list()
        volumes = window["volume"].cast(pl.Float64).to_list()
        atrs = window["atr"].to_list()

        current_atr = atrs[-1] if atrs[-1] is not None else 1.0
        avg_volume = sum(v for v in volumes if v is not None) / max(
            sum(1 for v in volumes if v is not None), 1
        )

        # ── 가격 레인지 보합 판정 ──
        price_range = max(h for h in highs if h is not None) - min(
            l for l in lows if l is not None
        )
        is_consolidation = price_range <= current_atr * cfg.consolidation_atr_ratio

        # ── Higher-High / Higher-Low 연속 횟수 ──
        hh_hl_count = self._count_consecutive_hh_hl(highs, lows)

        # ── Lower-High / Lower-Low 연속 횟수 ──
        lh_ll_count = self._count_consecutive_lh_ll(highs, lows)

        # ── 양봉/음봉 평균 거래량 ──
        is_up_bar_list = window["is_up_bar"].to_list()
        up_vols = [
            v for v, u in zip(volumes, is_up_bar_list) if u is True and v is not None
        ]
        down_vols = [
            v
            for v, u in zip(volumes, is_up_bar_list)
            if u is not True and v is not None
        ]
        avg_up_vol = sum(up_vols) / max(len(up_vols), 1)
        avg_down_vol = sum(down_vols) / max(len(down_vols), 1)

        # ── 거래량 스파이크 (마지막 봉) ──
        last_volume = volumes[-1] if volumes[-1] is not None else 0.0
        has_volume_spike = last_volume >= cfg.volume_spike_ratio * avg_volume

        # ── 종가 위치 (레인지 내 비율, 0=최저 1=최고) ──
        range_min = min(l for l in lows if l is not None)
        range_max = max(h for h in highs if h is not None)
        range_span = range_max - range_min
        close_position = (
            (closes[-1] - range_min) / range_span if range_span > 0 else 0.5
        )

        # ── 지지/저항 ──
        last_row = df.row(n - 1, named=True)
        support_level = last_row.get("support_level")
        resistance_level = last_row.get("resistance_level")

        # ── 국면 판정 ──
        candidates: list[_WyckoffDetection] = []

        # Accumulation (보합 + Spring)
        if is_consolidation:
            conf = 0.5
            detail_parts = ["보합 구간 감지"]
            if has_volume_spike and close_position >= (1.0 - cfg.close_position_threshold):
                conf += 0.3
                detail_parts.append("Spring 시그널 (거래량 스파이크 + 종가 상위)")
            if support_level is not None:
                close_val = closes[-1]
                if close_val is not None and abs(close_val - support_level) <= current_atr * cfg.consolidation_atr_ratio:
                    conf += 0.1
                    detail_parts.append("지지선 근접")
            candidates.append(
                _WyckoffDetection(
                    WyckoffPhase.ACCUMULATION,
                    min(conf, 1.0),
                    " / ".join(detail_parts),
                )
            )

        # Distribution (보합 + Upthrust — 저항선 근처)
        if is_consolidation:
            conf = 0.5
            detail_parts = ["보합 구간 감지 (저항선 근처)"]
            # Upthrust: 거래량 스파이크 + 종가가 하위에 위치 (실패한 돌파)
            if has_volume_spike and close_position <= cfg.close_position_threshold:
                conf += 0.3
                detail_parts.append("Upthrust 시그널 (거래량 스파이크 + 종가 하위)")
            # 고거래량 음봉이 저항 근처
            if resistance_level is not None and avg_down_vol > avg_up_vol:
                last_close = closes[-1]
                if last_close is not None and abs(last_close - resistance_level) <= current_atr * cfg.consolidation_atr_ratio:
                    conf += 0.1
                    detail_parts.append("저항선 근처 음봉 거래량 우세")
            candidates.append(
                _WyckoffDetection(
                    WyckoffPhase.DISTRIBUTION,
                    min(conf, 1.0),
                    " / ".join(detail_parts),
                )
            )

        # Markup (상승 추세)
        if hh_hl_count >= cfg.trend_consecutive_count:
            conf = 0.5 + min(hh_hl_count - cfg.trend_consecutive_count, 5) * 0.05
            detail_parts = [
                f"Higher High/Low {hh_hl_count}회 연속"
            ]
            if avg_up_vol >= cfg.volume_trend_ratio * max(avg_down_vol, 1e-10):
                conf += 0.2
                detail_parts.append("양봉 거래량 우세")
            candidates.append(
                _WyckoffDetection(
                    WyckoffPhase.MARKUP,
                    min(conf, 1.0),
                    " / ".join(detail_parts),
                )
            )

        # Markdown (하락 추세)
        if lh_ll_count >= cfg.trend_consecutive_count:
            conf = 0.5 + min(lh_ll_count - cfg.trend_consecutive_count, 5) * 0.05
            detail_parts = [
                f"Lower High/Low {lh_ll_count}회 연속"
            ]
            if avg_down_vol >= cfg.volume_trend_ratio * max(avg_up_vol, 1e-10):
                conf += 0.2
                detail_parts.append("음봉 거래량 우세")
            candidates.append(
                _WyckoffDetection(
                    WyckoffPhase.MARKDOWN,
                    min(conf, 1.0),
                    " / ".join(detail_parts),
                )
            )

        # 최고 신뢰도 후보 선택
        if not candidates:
            return _WyckoffDetection(WyckoffPhase.UNKNOWN, 0.0, "국면 판별 불가")

        best = max(candidates, key=lambda d: d.confidence)

        # 최소 신뢰도 미달 시 UNKNOWN 반환
        if best.confidence < cfg.min_confidence:
            return _WyckoffDetection(
                WyckoffPhase.UNKNOWN,
                best.confidence,
                f"신뢰도 미달 ({best.confidence:.2f} < {cfg.min_confidence})",
            )

        return best

    # ────────────────────────────────────────────────────────────────────────
    # 캔들 패턴 탐지
    # ────────────────────────────────────────────────────────────────────────

    def detect_candle_patterns(self, df: pl.DataFrame) -> list[_CandlePattern]:
        """
        캔들스틱 패턴을 탐지합니다.

        모든 패턴은 **거래량 필터**를 적용합니다:
        해당 봉의 거래량이 직전 ``volume_filter_lookback`` 봉 평균 거래량 미만이면 무시.

        탐지 패턴
        ---------
        - Hammer / Inverted Hammer
        - Bullish Engulfing / Bearish Engulfing
        - Morning Star / Evening Star
        - Bullish Marubozu / Bearish Marubozu
        - Doji (거래량 스파이크 동반 시에만 유효)

        Parameters
        ----------
        df : pl.DataFrame
            지표가 계산된 OHLCV DataFrame.

        Returns
        -------
        list[_CandlePattern]
            탐지된 캔들 패턴 리스트.
        """
        patterns: list[_CandlePattern] = []
        vol_lookback = self._candle_cfg.volume_filter_lookback

        if df.height < vol_lookback + 3:
            return patterns

        opens = df["open"].to_list()
        highs = df["high"].to_list()
        lows = df["low"].to_list()
        closes = df["close"].to_list()
        volumes = df["volume"].cast(pl.Float64).to_list()
        vol_mas = df["vol_ma"].to_list()
        vol_ratios = df["vol_ratio"].to_list()

        # 마지막 봉부터 최대 vol_lookback 범위 내에서 탐지
        # (최근 패턴이 가장 실행 가능하므로 마지막 몇 봉에 집중)
        scan_start = max(vol_lookback, 2)
        scan_end = df.height

        for i in range(scan_start, scan_end):
            # ── 거래량 필터: 현재 봉 거래량 < 평균 거래량 → 스킵 ──
            current_vol = volumes[i] if volumes[i] is not None else 0.0
            avg_vol = vol_mas[i] if vol_mas[i] is not None else 0.0
            if avg_vol > 0 and current_vol < avg_vol:
                continue

            o, h, l, c = opens[i], highs[i], lows[i], closes[i]
            if None in (o, h, l, c):
                continue

            body = abs(c - o)
            total_range = h - l
            if total_range <= 0:
                continue

            upper_shadow = h - max(o, c)
            lower_shadow = min(o, c) - l
            body_ratio = body / total_range

            vol_ratio = vol_ratios[i] if vol_ratios[i] is not None else 1.0

            # ── Hammer (망치형) ──
            # 작은 실체가 상단, 긴 아래꼬리 (≥ 실체의 2배), 짧은 윗꼬리
            if (
                lower_shadow >= body * 2
                and upper_shadow <= body * 0.5
                and body_ratio <= 0.35
                and c >= o  # 양봉 해머 선호
            ):
                confidence = min(0.6 + (lower_shadow / total_range) * 0.3, 0.95)
                if vol_ratio >= self._wyckoff_cfg.volume_spike_ratio:
                    confidence = min(confidence + 0.1, 1.0)
                patterns.append(
                    _CandlePattern("Hammer", confidence, Direction.BULLISH, i)
                )

            # ── Inverted Hammer (역망치형) ──
            # 작은 실체가 하단, 긴 윗꼬리 (≥ 실체의 2배), 짧은 아래꼬리
            elif (
                upper_shadow >= body * 2
                and lower_shadow <= body * 0.5
                and body_ratio <= 0.35
            ):
                confidence = min(0.55 + (upper_shadow / total_range) * 0.3, 0.9)
                patterns.append(
                    _CandlePattern("Inverted Hammer", confidence, Direction.BULLISH, i)
                )

            # ── Bullish Marubozu (양봉 마루보즈) ──
            # 실체가 전체 레인지의 95% 이상, 양봉
            elif body_ratio >= 0.95 and c > o:
                confidence = min(0.7 + body_ratio * 0.2, 0.95)
                patterns.append(
                    _CandlePattern("Bullish Marubozu", confidence, Direction.BULLISH, i)
                )

            # ── Bearish Marubozu (음봉 마루보즈) ──
            elif body_ratio >= 0.95 and c < o:
                confidence = min(0.7 + body_ratio * 0.2, 0.95)
                patterns.append(
                    _CandlePattern("Bearish Marubozu", confidence, Direction.BEARISH, i)
                )

            # ── Doji ── (거래량 스파이크 동반 시에만 유효)
            elif body_ratio <= 0.05:
                if vol_ratio >= self._wyckoff_cfg.volume_spike_ratio:
                    confidence = min(0.5 + vol_ratio * 0.1, 0.85)
                    patterns.append(
                        _CandlePattern("Doji", confidence, Direction.NEUTRAL, i)
                    )

            # ── Engulfing 패턴 (이전 봉과 비교) ──
            if i >= 1:
                prev_o, prev_c = opens[i - 1], closes[i - 1]
                if prev_o is not None and prev_c is not None:
                    prev_body = abs(prev_c - prev_o)

                    # Bullish Engulfing: 이전 음봉을 현재 양봉이 감싸는 패턴
                    if (
                        prev_c < prev_o  # 이전 봉 음봉
                        and c > o  # 현재 봉 양봉
                        and o <= prev_c  # 현재 시가 ≤ 이전 종가
                        and c >= prev_o  # 현재 종가 ≥ 이전 시가
                        and body > prev_body
                    ):
                        confidence = min(0.65 + (body / max(prev_body, 1e-10)) * 0.1, 0.95)
                        patterns.append(
                            _CandlePattern("Bullish Engulfing", confidence, Direction.BULLISH, i)
                        )

                    # Bearish Engulfing: 이전 양봉을 현재 음봉이 감싸는 패턴
                    elif (
                        prev_c > prev_o  # 이전 봉 양봉
                        and c < o  # 현재 봉 음봉
                        and o >= prev_c  # 현재 시가 ≥ 이전 종가
                        and c <= prev_o  # 현재 종가 ≤ 이전 시가
                        and body > prev_body
                    ):
                        confidence = min(0.65 + (body / max(prev_body, 1e-10)) * 0.1, 0.95)
                        patterns.append(
                            _CandlePattern("Bearish Engulfing", confidence, Direction.BEARISH, i)
                        )

            # ── Morning Star (3봉 패턴) ──
            if i >= 2:
                o1, c1 = opens[i - 2], closes[i - 2]
                o2, h2, l2, c2 = opens[i - 1], highs[i - 1], lows[i - 1], closes[i - 1]
                o3, c3 = o, c

                if None not in (o1, c1, o2, h2, l2, c2, o3, c3):
                    body1 = abs(c1 - o1)
                    body2 = abs(c2 - o2)
                    range2 = h2 - l2 if h2 - l2 > 0 else 1e-10
                    body3 = abs(c3 - o3)

                    # 첫째 봉 = 큰 음봉, 둘째 봉 = 작은 실체(스타), 셋째 봉 = 큰 양봉
                    if (
                        c1 < o1  # 첫째 음봉
                        and body1 > total_range * 0.3  # 상당한 크기
                        and body2 / range2 <= 0.3  # 스타 (작은 실체)
                        and c3 > o3  # 셋째 양봉
                        and body3 > total_range * 0.3
                        and c3 > (o1 + c1) / 2  # 셋째 종가가 첫째 실체 중간 이상
                    ):
                        confidence = 0.75
                        patterns.append(
                            _CandlePattern("Morning Star", confidence, Direction.BULLISH, i - 2)
                        )

            # ── Evening Star (3봉 패턴) ──
            if i >= 2:
                o1, c1 = opens[i - 2], closes[i - 2]
                o2, h2, l2, c2 = opens[i - 1], highs[i - 1], lows[i - 1], closes[i - 1]
                o3, c3 = o, c

                if None not in (o1, c1, o2, h2, l2, c2, o3, c3):
                    body1 = abs(c1 - o1)
                    body2 = abs(c2 - o2)
                    range2 = h2 - l2 if h2 - l2 > 0 else 1e-10
                    body3 = abs(c3 - o3)

                    # 첫째 봉 = 큰 양봉, 둘째 봉 = 작은 실체(스타), 셋째 봉 = 큰 음봉
                    if (
                        c1 > o1  # 첫째 양봉
                        and body1 > total_range * 0.3
                        and body2 / range2 <= 0.3  # 스타
                        and c3 < o3  # 셋째 음봉
                        and body3 > total_range * 0.3
                        and c3 < (o1 + c1) / 2  # 셋째 종가가 첫째 실체 중간 이하
                    ):
                        confidence = 0.75
                        patterns.append(
                            _CandlePattern("Evening Star", confidence, Direction.BEARISH, i - 2)
                        )

        return patterns

    # ────────────────────────────────────────────────────────────────────────
    # 가격 구조 패턴 탐지
    # ────────────────────────────────────────────────────────────────────────

    def detect_price_structures(self, df: pl.DataFrame) -> list[_PriceStructurePattern]:
        """
        가격 구조 패턴을 탐지합니다.

        탐지 항목
        ---------
        - **Support/Resistance 터치**: 피벗 포인트 기반 3+ 터치.
        - **Head & Shoulders** (역 H&S 포함).
        - **Double Top / Double Bottom**.
        - **ADX 추세 강도** 기반 추세/횡보 판정.

        Parameters
        ----------
        df : pl.DataFrame
            지표가 계산된 OHLCV DataFrame.

        Returns
        -------
        list[_PriceStructurePattern]
            탐지된 가격 구조 패턴 리스트.
        """
        patterns: list[_PriceStructurePattern] = []
        if df.height < self._wyckoff_cfg.consolidation_lookback:
            return patterns

        # ── ADX 기반 추세/횡보 판정 ──
        adx_patterns = self._detect_adx_regime(df)
        patterns.extend(adx_patterns)

        # ── 지지/저항 터치 패턴 ──
        sr_patterns = self._detect_support_resistance_touch(df)
        patterns.extend(sr_patterns)

        # ── Head & Shoulders ──
        hs_patterns = self._detect_head_and_shoulders(df)
        patterns.extend(hs_patterns)

        # ── Double Top / Double Bottom ──
        dt_patterns = self._detect_double_top_bottom(df)
        patterns.extend(dt_patterns)

        return patterns

    # ────────────────────────────────────────────────────────────────────────
    # 내부 유틸리티 — Wyckoff 보조
    # ────────────────────────────────────────────────────────────────────────

    @staticmethod
    def _count_consecutive_hh_hl(
        highs: list[float | None],
        lows: list[float | None],
    ) -> int:
        """
        끝에서부터 역방향으로 Higher High + Higher Low 연속 횟수를 카운트합니다.

        Parameters
        ----------
        highs : list[float | None]
            고가 리스트.
        lows : list[float | None]
            저가 리스트.

        Returns
        -------
        int
            연속 HH+HL 횟수.
        """
        count = 0
        for i in range(len(highs) - 1, 0, -1):
            h_curr, h_prev = highs[i], highs[i - 1]
            l_curr, l_prev = lows[i], lows[i - 1]
            if None in (h_curr, h_prev, l_curr, l_prev):
                break
            if h_curr > h_prev and l_curr > l_prev:
                count += 1
            else:
                break
        return count

    @staticmethod
    def _count_consecutive_lh_ll(
        highs: list[float | None],
        lows: list[float | None],
    ) -> int:
        """
        끝에서부터 역방향으로 Lower High + Lower Low 연속 횟수를 카운트합니다.

        Parameters
        ----------
        highs : list[float | None]
            고가 리스트.
        lows : list[float | None]
            저가 리스트.

        Returns
        -------
        int
            연속 LH+LL 횟수.
        """
        count = 0
        for i in range(len(highs) - 1, 0, -1):
            h_curr, h_prev = highs[i], highs[i - 1]
            l_curr, l_prev = lows[i], lows[i - 1]
            if None in (h_curr, h_prev, l_curr, l_prev):
                break
            if h_curr < h_prev and l_curr < l_prev:
                count += 1
            else:
                break
        return count

    # ────────────────────────────────────────────────────────────────────────
    # 내부 유틸리티 — 가격 구조 보조
    # ────────────────────────────────────────────────────────────────────────

    def _detect_adx_regime(self, df: pl.DataFrame) -> list[_PriceStructurePattern]:
        """
        ADX 기반 추세/횡보 국면을 탐지합니다.

        - ADX ≥ adx_trend_threshold → 추세 (Trending)
        - ADX < adx_sideways_threshold → 횡보 (Sideways/Range-bound)

        추세 시 +DI, -DI 비교로 방향 결정.

        Parameters
        ----------
        df : pl.DataFrame
            adx, plus_di, minus_di 컬럼 필수.

        Returns
        -------
        list[_PriceStructurePattern]
        """
        patterns: list[_PriceStructurePattern] = []
        trend_threshold = self._indicator_cfg.adx_trend_threshold
        sideways_threshold = self._indicator_cfg.adx_sideways_threshold
        first_idx = self._wyckoff_cfg.consolidation_lookback - 1

        for bar_idx in range(first_idx, df.height):
            row = df.row(bar_idx, named=True)
            adx_val = row.get("adx")
            plus_di_val = row.get("plus_di")
            minus_di_val = row.get("minus_di")
            if adx_val is None:
                continue

            if adx_val >= trend_threshold:
                if plus_di_val is not None and minus_di_val is not None:
                    direction = (
                        Direction.BULLISH
                        if plus_di_val > minus_di_val
                        else Direction.BEARISH
                    )
                else:
                    direction = Direction.NEUTRAL
                confidence = min(
                    0.5 + (adx_val - trend_threshold) / 50.0,
                    0.95,
                )
                patterns.append(
                    _PriceStructurePattern(
                        pattern_name="Strong Trend",
                        confidence=confidence,
                        direction=direction,
                        bar_index=bar_idx,
                    )
                )
            elif adx_val < sideways_threshold:
                confidence = min(
                    0.5 + (sideways_threshold - adx_val) / 20.0,
                    0.85,
                )
                patterns.append(
                    _PriceStructurePattern(
                        pattern_name="Sideways Range",
                        confidence=confidence,
                        direction=Direction.NEUTRAL,
                        bar_index=bar_idx,
                    )
                )

        return patterns

    def _detect_support_resistance_touch(
        self,
        df: pl.DataFrame,
    ) -> list[_PriceStructurePattern]:
        """
        현재 가격이 지지/저항 레벨에 근접했는지 탐지합니다.

        근접 판정 기준: ATR × consolidation_atr_ratio 이내.

        Parameters
        ----------
        df : pl.DataFrame
            support_level, resistance_level, atr, close 컬럼 필수.

        Returns
        -------
        list[_PriceStructurePattern]
        """
        patterns: list[_PriceStructurePattern] = []
        first_idx = self._wyckoff_cfg.consolidation_lookback - 1

        for bar_idx in range(first_idx, df.height):
            row = df.row(bar_idx, named=True)
            close = row.get("close")
            atr_val = row.get("atr")
            support = row.get("support_level")
            resistance = row.get("resistance_level")
            if close is None or atr_val is None or atr_val <= 0:
                continue
            tolerance = atr_val * self._wyckoff_cfg.consolidation_atr_ratio

            if support is not None and abs(close - support) <= tolerance:
                dist_ratio = 1.0 - abs(close - support) / tolerance
                patterns.append(
                    _PriceStructurePattern(
                        pattern_name="Support Touch",
                        confidence=min(0.5 + dist_ratio * 0.35, 0.9),
                        direction=Direction.BULLISH,
                        bar_index=bar_idx,
                        support=support,
                    )
                )

            if resistance is not None and abs(close - resistance) <= tolerance:
                dist_ratio = 1.0 - abs(close - resistance) / tolerance
                patterns.append(
                    _PriceStructurePattern(
                        pattern_name="Resistance Touch",
                        confidence=min(0.5 + dist_ratio * 0.35, 0.9),
                        direction=Direction.BEARISH,
                        bar_index=bar_idx,
                        resistance=resistance,
                    )
                )

        return patterns

    def _detect_head_and_shoulders(
        self,
        df: pl.DataFrame,
    ) -> list[_PriceStructurePattern]:
        """
        Head & Shoulders (H&S) 및 Inverse H&S 패턴을 탐지합니다.

        탐지 로직:
        - 최근 lookback 봉 내에서 로컬 피봇 (고점/저점)을 추출.
        - 3개의 연속 고점(혹은 저점)이 A < B > C 패턴 (H&S) 이면 탐지.
        - 역 H&S: A > B < C 패턴.

        Parameters
        ----------
        df : pl.DataFrame
            high, low 컬럼 필수.

        Returns
        -------
        list[_PriceStructurePattern]
        """
        patterns: list[_PriceStructurePattern] = []
        n = df.height
        lookback = self._wyckoff_cfg.consolidation_lookback
        pivot_order = 2
        if n < lookback:
            return patterns

        highs = df["high"].to_list()
        lows = df["low"].to_list()
        atrs = df["atr"].to_list()

        # 로컬 피봇 고점 추출 (±2봉 비교)
        pivot_highs = self._find_pivot_points(
            highs, mode="high", order=pivot_order
        )
        pivot_lows = self._find_pivot_points(
            lows, mode="low", order=pivot_order
        )

        # Head & Shoulders (베어리시): 고점이 A < B > C, 양쪽 어깨가 비슷
        if len(pivot_highs) >= 3:
            for j in range(len(pivot_highs) - 2):
                idx_a, val_a = pivot_highs[j]
                idx_b, val_b = pivot_highs[j + 1]
                idx_c, val_c = pivot_highs[j + 2]
                confirmation_idx = idx_c + pivot_order
                if idx_c - idx_a >= lookback or confirmation_idx >= n:
                    continue
                current_atr = atrs[confirmation_idx] or 1.0
                tolerance = (
                    current_atr
                    * self._wyckoff_cfg.consolidation_atr_ratio
                )

                if val_b > val_a and val_b > val_c:
                    # 양쪽 어깨의 높이가 유사한지 확인
                    if abs(val_a - val_c) <= tolerance:
                        neckline = (
                            min(lows[idx_a:idx_c + 1])
                            if all(l is not None for l in lows[idx_a:idx_c + 1])
                            else None
                        )
                        head_height = val_b - ((val_a + val_c) / 2)
                        confidence = min(0.6 + head_height / max(current_atr * 5, 1e-10) * 0.2, 0.9)
                        patterns.append(
                            _PriceStructurePattern(
                                pattern_name="Head and Shoulders",
                                confidence=confidence,
                                direction=Direction.BEARISH,
                                bar_index=confirmation_idx,
                                resistance=val_b,
                                support=neckline,
                            )
                        )

        # Inverse Head & Shoulders (불리시): 저점이 A > B < C, 양쪽 어깨가 비슷
        if len(pivot_lows) >= 3:
            for j in range(len(pivot_lows) - 2):
                idx_a, val_a = pivot_lows[j]
                idx_b, val_b = pivot_lows[j + 1]
                idx_c, val_c = pivot_lows[j + 2]
                confirmation_idx = idx_c + pivot_order
                if idx_c - idx_a >= lookback or confirmation_idx >= n:
                    continue
                current_atr = atrs[confirmation_idx] or 1.0
                tolerance = (
                    current_atr
                    * self._wyckoff_cfg.consolidation_atr_ratio
                )

                if val_b < val_a and val_b < val_c:
                    if abs(val_a - val_c) <= tolerance:
                        neckline = (
                            max(highs[idx_a:idx_c + 1])
                            if all(h is not None for h in highs[idx_a:idx_c + 1])
                            else None
                        )
                        head_depth = ((val_a + val_c) / 2) - val_b
                        confidence = min(0.6 + head_depth / max(current_atr * 5, 1e-10) * 0.2, 0.9)
                        patterns.append(
                            _PriceStructurePattern(
                                pattern_name="Inverse Head and Shoulders",
                                confidence=confidence,
                                direction=Direction.BULLISH,
                                bar_index=confirmation_idx,
                                support=val_b,
                                resistance=neckline,
                            )
                        )

        return patterns

    def _detect_double_top_bottom(
        self,
        df: pl.DataFrame,
    ) -> list[_PriceStructurePattern]:
        """
        Double Top / Double Bottom 패턴을 탐지합니다.

        탐지 로직:
        - 최근 lookback 봉 내에서 로컬 피봇 추출.
        - 두 피봇 고점(저점)이 ATR × atr_tolerance 이내로 유사 → Double Top(Bottom).

        Parameters
        ----------
        df : pl.DataFrame
            high, low, atr 컬럼 필수.

        Returns
        -------
        list[_PriceStructurePattern]
        """
        patterns: list[_PriceStructurePattern] = []
        n = df.height
        lookback = self._wyckoff_cfg.consolidation_lookback
        pivot_order = 2
        if n < lookback:
            return patterns

        highs = df["high"].to_list()
        lows = df["low"].to_list()
        atrs = df["atr"].to_list()

        pivot_highs = self._find_pivot_points(
            highs, mode="high", order=pivot_order
        )
        pivot_lows = self._find_pivot_points(
            lows, mode="low", order=pivot_order
        )

        # Double Top (베어리시): 두 고점이 유사한 레벨
        if len(pivot_highs) >= 2:
            for j in range(len(pivot_highs) - 1):
                idx_a, val_a = pivot_highs[j]
                idx_b, val_b = pivot_highs[j + 1]
                confirmation_idx = idx_b + pivot_order
                if idx_b - idx_a >= lookback or confirmation_idx >= n:
                    continue
                current_atr = atrs[confirmation_idx] or 1.0
                tolerance = (
                    current_atr
                    * self._wyckoff_cfg.consolidation_atr_ratio
                )

                # 두 피봇 사이에 최소 3봉 간격
                if idx_b - idx_a >= 3 and abs(val_a - val_b) <= tolerance:
                    # 두 피봇 사이 저점 (넥라인)
                    between_lows = lows[idx_a:idx_b + 1]
                    valid_lows = [l for l in between_lows if l is not None]
                    neckline = min(valid_lows) if valid_lows else None

                    confidence = min(
                        0.6 + (1.0 - abs(val_a - val_b) / max(tolerance, 1e-10)) * 0.25,
                        0.9,
                    )
                    patterns.append(
                        _PriceStructurePattern(
                            pattern_name="Double Top",
                            confidence=confidence,
                            direction=Direction.BEARISH,
                            bar_index=confirmation_idx,
                            resistance=(val_a + val_b) / 2,
                            support=neckline,
                        )
                    )

        # Double Bottom (불리시): 두 저점이 유사한 레벨
        if len(pivot_lows) >= 2:
            for j in range(len(pivot_lows) - 1):
                idx_a, val_a = pivot_lows[j]
                idx_b, val_b = pivot_lows[j + 1]
                confirmation_idx = idx_b + pivot_order
                if idx_b - idx_a >= lookback or confirmation_idx >= n:
                    continue
                current_atr = atrs[confirmation_idx] or 1.0
                tolerance = (
                    current_atr
                    * self._wyckoff_cfg.consolidation_atr_ratio
                )

                if idx_b - idx_a >= 3 and abs(val_a - val_b) <= tolerance:
                    between_highs = highs[idx_a:idx_b + 1]
                    valid_highs = [h for h in between_highs if h is not None]
                    neckline = max(valid_highs) if valid_highs else None

                    confidence = min(
                        0.6 + (1.0 - abs(val_a - val_b) / max(tolerance, 1e-10)) * 0.25,
                        0.9,
                    )
                    patterns.append(
                        _PriceStructurePattern(
                            pattern_name="Double Bottom",
                            confidence=confidence,
                            direction=Direction.BULLISH,
                            bar_index=confirmation_idx,
                            support=(val_a + val_b) / 2,
                            resistance=neckline,
                        )
                    )

        return patterns

    @staticmethod
    def _find_pivot_points(
        values: list[float | None],
        mode: str = "high",
        order: int = 2,
    ) -> list[tuple[int, float]]:
        """
        로컬 피봇 포인트(극점)를 탐지합니다.

        Parameters
        ----------
        values : list[float | None]
            가격 값 리스트.
        mode : str
            'high' = 로컬 최고점, 'low' = 로컬 최저점.
        order : int
            좌우 비교 범위 (±order 봉).

        Returns
        -------
        list[tuple[int, float]]
            (인덱스, 값) 튜플 리스트.
        """
        pivots: list[tuple[int, float]] = []

        for i in range(order, len(values) - order):
            val = values[i]
            if val is None:
                continue

            neighbors = values[i - order : i] + values[i + 1 : i + order + 1]
            valid_neighbors = [n for n in neighbors if n is not None]

            if not valid_neighbors:
                continue

            if mode == "high" and all(val >= n for n in valid_neighbors):
                pivots.append((i, val))
            elif mode == "low" and all(val <= n for n in valid_neighbors):
                pivots.append((i, val))

        return pivots
