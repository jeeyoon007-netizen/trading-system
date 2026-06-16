"""
StockPulse Research Layer — Market Analysis Engine

시장 환경을 종합 판단하여 개별 종목 진입 전에 매크로 리스크를 평가합니다.
샘플 데이터 환경에서 동작하도록, 대상 종목들의 집계 데이터를 통해
수급·섹터·리스크 지표를 시뮬레이션합니다.

주요 기능:
    1. 수급 분석 (외국인/기관 순매수 방향, 프로그램 매매 비중, 신용잔고 비율)
    2. 주도 섹터 분석 (섹터별 평균 수익률·거래량 변동)
    3. 시장 리스크 스코어 산출 (가중합 기반 매크로 리스크)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

import polars as pl

from schemas import (
    Direction,
    MarketAnalysisResult,
    ResearchConfig,
)

logger = logging.getLogger(__name__)




@dataclass
class _SupplyDemandMetrics:
    """수급 분석 중간 결과를 담는 내부 데이터 컨테이너."""

    simulated_foreign_net_direction: Direction = Direction.NEUTRAL
    simulated_institutional_net_direction: Direction = Direction.NEUTRAL
    simulated_program_trading_dominant: bool = False
    simulated_credit_deposit_ratio: float = 0.0


@dataclass
class _SectorMetrics:
    """섹터 분석 중간 결과를 담는 내부 데이터 컨테이너."""

    leading_sectors: list[str] = field(default_factory=list)
    sector_scores: dict[str, float] = field(default_factory=dict)


@dataclass
class _RiskComponents:
    """리스크 스코어 산출 시 개별 구성 요소를 기록하는 컨테이너."""

    kospi_decline: bool = False
    kosdaq_decline: bool = False
    credit_overheat: bool = False
    foreign_selling_consecutive: bool = False
    low_volume: bool = False
    high_put_call_ratio: bool = False


class MarketAnalysisEngine:
    """시장 환경 분석 엔진.

    개별 종목 진입 판단 이전에 시장 전체의 수급, 섹터 흐름,
    매크로 리스크를 평가하여 시장 거부(veto) 여부를 결정합니다.

    Attributes:
        config: 전체 연구 설정 객체.
        ma_config: 시장 분석 전용 설정 섹션.
    """

    def __init__(self, config: ResearchConfig) -> None:
        """MarketAnalysisEngine을 초기화합니다.

        Args:
            config: ResearchConfig 인스턴스. ``market_analysis`` 섹션이
                    엔진의 모든 임계값과 가중치를 제공합니다.
        """
        self.config = config
        self.ma_config = config.market_analysis
        if self.ma_config.data_mode != "simulation":
            raise ValueError(
                "live market analysis requires a real market-data schema; "
                "simulated proxy fields cannot be used for deployment"
            )
        logger.info(
            "MarketAnalysisEngine 초기화 완료 (risk_limit=%.1f)",
            self.ma_config.market_macro_risk_score_limit,
        )

    # ─── Public API ──────────────────────────────────────────────────────

    def analyze(
        self,
        stock_dfs: dict[str, pl.DataFrame],
        current_bar_idx: int,
    ) -> MarketAnalysisResult:
        """시장 환경을 종합 분석합니다.

        대상 종목들의 가격·거래량 데이터를 집계하여 시장 수준의
        수급, 섹터, 리스크 지표를 시뮬레이션합니다.

        Args:
            stock_dfs: 종목 코드 → Polars DataFrame 매핑.
                       각 DataFrame은 OHLCV 및 지표 컬럼을 포함합니다.
            current_bar_idx: 분석 기준 바 인덱스 (0-indexed).

        Returns:
            MarketAnalysisResult: 수급 방향, 주도 섹터, 리스크 스코어 등
            시장 환경 판단 결과.
        """
        if not stock_dfs:
            logger.warning("빈 stock_dfs가 전달됨 — 중립 결과 반환")
            return MarketAnalysisResult()

        # 1) 수급 분석
        supply_demand = self.analyze_supply_demand(stock_dfs, current_bar_idx)

        # 2) 섹터 분석
        sector_metrics = self.analyze_sectors(stock_dfs, current_bar_idx)

        # 3) 리스크 스코어 산출
        risk_score, risk_components = self.compute_risk_score(
            stock_dfs, current_bar_idx, supply_demand,
        )

        # 4) 거부(veto) 판정
        is_vetoed = risk_score > self.ma_config.market_macro_risk_score_limit
        veto_reason: Optional[str] = None
        if is_vetoed:
            veto_reason = self._build_veto_reason(risk_score, risk_components)
            logger.warning("시장 거부 발동: %s", veto_reason)

        result = MarketAnalysisResult(
            leading_sectors=sector_metrics.leading_sectors,
            sector_scores=sector_metrics.sector_scores,
            simulated_foreign_net_direction=supply_demand.simulated_foreign_net_direction,
            simulated_institutional_net_direction=supply_demand.simulated_institutional_net_direction,
            risk_score=min(risk_score, 100.0),
            simulated_credit_deposit_ratio=supply_demand.simulated_credit_deposit_ratio,
            simulated_program_trading_dominant=supply_demand.simulated_program_trading_dominant,
            is_vetoed=is_vetoed,
            veto_reason=veto_reason,
        )

        logger.info(
            "시장 분석 완료 — risk=%.1f, vetoed=%s, leading=%s",
            result.risk_score,
            result.is_vetoed,
            result.leading_sectors,
        )
        return result

    # ─── Supply-Demand Analysis ──────────────────────────────────────────

    def analyze_supply_demand(
        self,
        stock_dfs: dict[str, pl.DataFrame],
        current_bar_idx: int,
    ) -> _SupplyDemandMetrics:
        """수급 분석을 수행합니다.

        실제 외국인/기관 순매수 데이터가 없으므로, 가격·거래량
        패턴으로부터 수급 방향을 시뮬레이션합니다.

        시뮬레이션 로직:
            - **외국인/기관 5일 누적 순매수 방향**:
              5일 수익률 > 0 이고 평균 거래량이 증가 중이면 BULLISH.
            - **프로그램 매매 비중**:
              장중 거래량 분산(변동계수)이 높으면 program_trading_dominant.
            - **신용잔고 비율**:
              가격 변동성이 높은 구간에서 신용잔고 비율이 상승하는 것을
              시뮬레이션합니다.

        Args:
            stock_dfs: 종목 코드 → DataFrame 매핑.
            current_bar_idx: 현재 바 인덱스.

        Returns:
            _SupplyDemandMetrics: 수급 분석 결과.
        """
        lookback = self.ma_config.institutional_lookback_days
        metrics = _SupplyDemandMetrics()

        # 종목별 5일 수익률 및 거래량 추세를 수집
        bullish_signals = 0
        bearish_signals = 0
        total_stocks = 0

        program_cv_values: list[float] = []
        volatility_values: list[float] = []

        for stock_code, df in stock_dfs.items():
            if current_bar_idx < lookback:
                continue
            total_stocks += 1

            # 현재 바까지의 슬라이스
            window = df.slice(
                max(0, current_bar_idx - lookback + 1),
                min(lookback, current_bar_idx + 1),
            )
            if window.height < 2:
                continue

            close_col = window.get_column("close")
            volume_col = window.get_column("volume")

            # ── 5일 수익률
            first_close = close_col[0]
            last_close = close_col[-1]
            if first_close > 0:
                five_day_return = (last_close - first_close) / first_close
            else:
                five_day_return = 0.0

            # ── 평균 거래량 증가 추세: 전반부 vs 후반부
            mid = window.height // 2
            if mid > 0:
                first_half_vol = volume_col[:mid].mean()
                second_half_vol = volume_col[mid:].mean()
                volume_increasing = (
                    second_half_vol is not None
                    and first_half_vol is not None
                    and first_half_vol > 0
                    and second_half_vol > first_half_vol
                )
            else:
                volume_increasing = False

            # ── 수급 방향 판정
            if five_day_return > 0 and volume_increasing:
                bullish_signals += 1
            elif five_day_return < 0:
                bearish_signals += 1

            # ── 프로그램 매매 시뮬레이션: 거래량 변동계수(CV)
            vol_mean = volume_col.mean()
            vol_std = volume_col.std()
            if vol_mean is not None and vol_std is not None and vol_mean > 0:
                cv = vol_std / vol_mean
                program_cv_values.append(cv)

            # ── 신용잔고 시뮬레이션: 가격 변동성
            if close_col.len() >= 2:
                returns = close_col.diff().drop_nulls()
                if returns.len() > 0:
                    ret_std = returns.std()
                    ret_mean = close_col.mean()
                    if (
                        ret_std is not None
                        and ret_mean is not None
                        and ret_mean > 0
                    ):
                        volatility_values.append(ret_std / ret_mean)

        # ── 외국인 순매수 방향 결정
        if total_stocks > 0:
            bullish_ratio = bullish_signals / total_stocks
            bearish_ratio = bearish_signals / total_stocks
            if bullish_ratio > 0.5:
                metrics.simulated_foreign_net_direction = Direction.BULLISH
                metrics.simulated_institutional_net_direction = Direction.BULLISH
            elif bearish_ratio > 0.5:
                metrics.simulated_foreign_net_direction = Direction.BEARISH
                metrics.simulated_institutional_net_direction = Direction.BEARISH

        # ── 프로그램 매매 우위 판정
        if program_cv_values:
            avg_cv = sum(program_cv_values) / len(program_cv_values)
            metrics.simulated_program_trading_dominant = (
                avg_cv > self.ma_config.program_trading_threshold
            )

        # ── 신용잔고 비율 시뮬레이션
        if volatility_values:
            avg_vol = sum(volatility_values) / len(volatility_values)
            # 변동성을 0~1 범위의 비율로 정규화 (높은 변동성 → 높은 신용잔고)
            metrics.simulated_credit_deposit_ratio = min(avg_vol * 10.0, 1.0)

        logger.debug(
            "수급 분석: foreign=%s, institutional=%s, program=%s, credit=%.3f",
            metrics.simulated_foreign_net_direction.value,
            metrics.simulated_institutional_net_direction.value,
            metrics.simulated_program_trading_dominant,
            metrics.simulated_credit_deposit_ratio,
        )
        return metrics

    # ─── Leading Sector Analysis ─────────────────────────────────────────

    def analyze_sectors(
        self,
        stock_dfs: dict[str, pl.DataFrame],
        current_bar_idx: int,
    ) -> _SectorMetrics:
        """주도 섹터를 분석합니다.

        대상 종목을 시뮬레이션 섹터로 그룹핑한 뒤, 섹터별 평균 수익률과
        거래량 변화를 계산합니다. 거래량이 기준 대비 config의
        ``sector_volume_surge_ratio`` 이상 급증한 섹터를 주도 섹터로 판정합니다.

        Args:
            stock_dfs: 종목 코드 → DataFrame 매핑.
            current_bar_idx: 현재 바 인덱스.

        Returns:
            _SectorMetrics: 주도 섹터 목록과 섹터별 점수.
        """
        lookback = self.ma_config.institutional_lookback_days
        surge_ratio = self.ma_config.sector_volume_surge_ratio

        # 섹터별 수익률·거래량 비율 수집
        sector_returns: dict[str, list[float]] = {}
        sector_vol_ratios: dict[str, list[float]] = {}

        for stock_code, df in stock_dfs.items():
            sector = self.ma_config.sector_map.get(stock_code, "기타")

            if current_bar_idx < lookback:
                continue

            close_col = df.get_column("close")
            volume_col = df.get_column("volume")

            # 현재 수익률
            prev_close = close_col[current_bar_idx - 1] if current_bar_idx > 0 else None
            curr_close = close_col[current_bar_idx] if current_bar_idx < df.height else None

            if (
                prev_close is not None
                and curr_close is not None
                and prev_close > 0
            ):
                ret = (curr_close - prev_close) / prev_close
                sector_returns.setdefault(sector, []).append(ret)

            # 거래량 비율: 현재 거래량 / 과거 lookback 평균 거래량
            vol_window_start = max(0, current_bar_idx - lookback)
            vol_window = volume_col.slice(vol_window_start, lookback)
            avg_volume = vol_window.mean()
            curr_volume = (
                volume_col[current_bar_idx]
                if current_bar_idx < df.height
                else None
            )

            if (
                avg_volume is not None
                and curr_volume is not None
                and avg_volume > 0
            ):
                vol_ratio = curr_volume / avg_volume
                sector_vol_ratios.setdefault(sector, []).append(vol_ratio)

        # 섹터별 점수 및 주도 섹터 판정
        result = _SectorMetrics()
        all_sectors = set(sector_returns.keys()) | set(sector_vol_ratios.keys())

        for sector in all_sectors:
            returns = sector_returns.get(sector, [])
            vol_ratios = sector_vol_ratios.get(sector, [])

            avg_return = sum(returns) / len(returns) if returns else 0.0
            avg_vol_ratio = (
                sum(vol_ratios) / len(vol_ratios) if vol_ratios else 0.0
            )

            # 섹터 점수 = 수익률 기여 + 거래량 기여 (정규화된 합산)
            score = avg_return * 100.0 + avg_vol_ratio * 10.0
            result.sector_scores[sector] = round(score, 4)

            # 주도 섹터: 거래량 급증 기준 충족
            if avg_vol_ratio >= surge_ratio:
                result.leading_sectors.append(sector)

        # 점수 내림차순 정렬
        result.leading_sectors.sort(
            key=lambda s: result.sector_scores.get(s, 0.0),
            reverse=True,
        )

        logger.debug(
            "섹터 분석: leading=%s, scores=%s",
            result.leading_sectors,
            result.sector_scores,
        )
        return result

    # ─── Market Risk Score ───────────────────────────────────────────────

    def compute_risk_score(
        self,
        stock_dfs: dict[str, pl.DataFrame],
        current_bar_idx: int,
        supply_demand: _SupplyDemandMetrics,
    ) -> tuple[float, _RiskComponents]:
        """매크로 리스크 스코어를 산출합니다.

        가중합 방식으로 개별 리스크 요소를 합산합니다.
        모든 가중치는 config의 ``risk_score_weights``에서 가져옵니다.

        리스크 요소별 트리거 조건 (시뮬레이션):
            - **KOSPI 일간 수익률 < -1.5%**: 대형주 집계 수익률로 시뮬레이션.
            - **KOSDAQ 일간 수익률 < -2.0%**: 중소형주 집계 수익률로 시뮬레이션.
            - **신용잔고 비율 > 한도의 80%**: credit_deposit_ratio 기반.
            - **외국인 3일 연속 순매도**: 외국인 방향이 BEARISH이면 트리거.
            - **거래량 < 20일 평균의 60%**: 집계 거래량 비율로 시뮬레이션.
            - **Put/Call 비율 > 1.3**: 가격 변동성으로 시뮬레이션.

        Args:
            stock_dfs: 종목 코드 → DataFrame 매핑.
            current_bar_idx: 현재 바 인덱스.
            supply_demand: 수급 분석 결과 (_SupplyDemandMetrics).

        Returns:
            tuple: (risk_score: float, components: _RiskComponents).
        """
        weights = self.ma_config.risk_score_weights
        components = _RiskComponents()
        score = 0.0

        # ── 시장 수익률 시뮬레이션 (KOSPI/KOSDAQ)
        kospi_return, kosdaq_return = self._simulate_market_returns(
            stock_dfs, current_bar_idx,
        )

        # KOSPI 하락 체크
        if kospi_return < self.ma_config.kospi_decline_threshold:
            components.kospi_decline = True
            score += weights.kospi_decline

        # KOSDAQ 하락 체크
        if kosdaq_return < self.ma_config.kosdaq_decline_threshold:
            components.kosdaq_decline = True
            score += weights.kosdaq_decline

        # ── 신용잔고 과열 체크
        credit_limit = self.ma_config.credit_deposit_ratio_limit
        if credit_limit > 0 and supply_demand.simulated_credit_deposit_ratio > (
            credit_limit * 0.8
        ):
            components.credit_overheat = True
            score += weights.credit_overheat

        # ── 외국인 연속 순매도 체크
        if supply_demand.simulated_foreign_net_direction == Direction.BEARISH:
            # 시뮬레이션: 현재 BEARISH이면 3일 연속으로 간주
            components.foreign_selling_consecutive = True
            score += weights.foreign_selling

        # ── 거래량 위축 체크
        volume_ratio = self._compute_aggregate_volume_ratio(
            stock_dfs, current_bar_idx,
        )
        if volume_ratio < self.ma_config.low_volume_ratio:
            components.low_volume = True
            score += weights.low_volume

        # ── Put/Call 비율 시뮬레이션 (변동성 기반)
        simulated_pcr = self._simulate_put_call_ratio(
            stock_dfs, current_bar_idx,
        )
        if simulated_pcr > self.ma_config.simulated_put_call_ratio_limit:
            components.high_put_call_ratio = True
            score += weights.put_call_ratio

        logger.debug(
            "리스크 스코어: %.1f (KOSPI=%.3f, KOSDAQ=%.3f, vol_ratio=%.2f, PCR=%.2f)",
            score,
            kospi_return,
            kosdaq_return,
            volume_ratio,
            simulated_pcr,
        )
        return score, components

    # ─── Private Helpers ─────────────────────────────────────────────────

    def _simulate_market_returns(
        self,
        stock_dfs: dict[str, pl.DataFrame],
        current_bar_idx: int,
    ) -> tuple[float, float]:
        """대상 종목을 대형주/중소형주로 나누어 시장 수익률을 시뮬레이션합니다.

        시뮬레이션 규칙:
            - 대형주(KOSPI 대용): 005930, 000660, 051910, 006400, 055550
            - 중소형주(KOSDAQ 대용): 035720, 035420, 068270 및 나머지

        Args:
            stock_dfs: 종목 코드 → DataFrame 매핑.
            current_bar_idx: 현재 바 인덱스.

        Returns:
            tuple: (kospi_simulated_return, kosdaq_simulated_return).
        """
        kospi_proxy_codes = set(self.ma_config.kospi_proxy_codes)

        kospi_returns: list[float] = []
        kosdaq_returns: list[float] = []

        for stock_code, df in stock_dfs.items():
            if current_bar_idx < 1 or current_bar_idx >= df.height:
                continue

            close_col = df.get_column("close")
            prev_close = close_col[current_bar_idx - 1]
            curr_close = close_col[current_bar_idx]

            if prev_close > 0:
                ret = (curr_close - prev_close) / prev_close
                if stock_code in kospi_proxy_codes:
                    kospi_returns.append(ret)
                else:
                    kosdaq_returns.append(ret)

        kospi_avg = (
            sum(kospi_returns) / len(kospi_returns)
            if kospi_returns
            else 0.0
        )
        kosdaq_avg = (
            sum(kosdaq_returns) / len(kosdaq_returns)
            if kosdaq_returns
            else 0.0
        )
        return kospi_avg, kosdaq_avg

    def _compute_aggregate_volume_ratio(
        self,
        stock_dfs: dict[str, pl.DataFrame],
        current_bar_idx: int,
    ) -> float:
        """전체 대상 종목의 거래량 비율을 계산합니다.

        현재 바 거래량 / 20일 평균 거래량의 종목 평균을 반환합니다.

        Args:
            stock_dfs: 종목 코드 → DataFrame 매핑.
            current_bar_idx: 현재 바 인덱스.

        Returns:
            float: 집계 거래량 비율 (1.0 = 평균과 동일).
        """
        ma_long = self.config.indicators.ma_long_period
        ratios: list[float] = []

        for _stock_code, df in stock_dfs.items():
            if current_bar_idx < ma_long or current_bar_idx >= df.height:
                continue

            volume_col = df.get_column("volume")

            # 20일 평균 거래량
            window_start = max(0, current_bar_idx - ma_long)
            window_len = current_bar_idx - window_start
            vol_window = volume_col.slice(window_start, window_len)
            avg_vol = vol_window.mean()

            curr_vol = volume_col[current_bar_idx]

            if avg_vol is not None and avg_vol > 0:
                ratios.append(curr_vol / avg_vol)

        if not ratios:
            return 1.0  # 데이터 불충분 시 정상 거래량으로 간주
        return sum(ratios) / len(ratios)

    def _simulate_put_call_ratio(
        self,
        stock_dfs: dict[str, pl.DataFrame],
        current_bar_idx: int,
    ) -> float:
        """변동성 기반으로 Put/Call 비율을 시뮬레이션합니다.

        높은 가격 변동성 → 높은 Put/Call 비율로 매핑합니다.
        실제 옵션 데이터가 없으므로, ATR 대비 가격 변동폭을 사용합니다.

        Args:
            stock_dfs: 종목 코드 → DataFrame 매핑.
            current_bar_idx: 현재 바 인덱스.

        Returns:
            float: 시뮬레이션된 Put/Call 비율.
        """
        atr_period = self.config.indicators.atr_period
        volatility_ratios: list[float] = []

        for _stock_code, df in stock_dfs.items():
            if current_bar_idx < atr_period or current_bar_idx >= df.height:
                continue

            close_col = df.get_column("close")
            high_col = df.get_column("high")
            low_col = df.get_column("low")

            # 간이 ATR 계산 (True Range의 평균)
            window_start = max(0, current_bar_idx - atr_period)
            window_len = current_bar_idx - window_start + 1

            highs = high_col.slice(window_start, window_len)
            lows = low_col.slice(window_start, window_len)
            closes = close_col.slice(window_start, window_len)

            # True Range = max(H-L, |H-prevC|, |L-prevC|)
            tr_values: list[float] = []
            for i in range(1, highs.len()):
                h = highs[i]
                l_val = lows[i]
                prev_c = closes[i - 1]
                tr = max(h - l_val, abs(h - prev_c), abs(l_val - prev_c))
                tr_values.append(tr)

            if not tr_values:
                continue

            atr = sum(tr_values) / len(tr_values)
            curr_close = close_col[current_bar_idx]

            if curr_close > 0 and atr > 0:
                # ATR/Close 비율이 높을수록 PCR이 높음
                # 정상적 시장: ~0.01~0.02, 변동성 높은 시장: ~0.03+
                atr_ratio = atr / curr_close
                # 0.02를 기준으로 1.0 매핑, 비례 스케일링
                pcr_simulated = atr_ratio / 0.02
                volatility_ratios.append(pcr_simulated)

        if not volatility_ratios:
            return 0.8  # 데이터 불충분 시 정상 수준
        return sum(volatility_ratios) / len(volatility_ratios)

    def _build_veto_reason(
        self,
        risk_score: float,
        components: _RiskComponents,
    ) -> str:
        """거부 사유 문자열을 생성합니다.

        Args:
            risk_score: 최종 리스크 스코어.
            components: 트리거된 리스크 구성 요소.

        Returns:
            str: 사람이 읽을 수 있는 거부 사유.
        """
        reasons: list[str] = []

        if components.kospi_decline:
            reasons.append("KOSPI 급락 감지")
        if components.kosdaq_decline:
            reasons.append("KOSDAQ 급락 감지")
        if components.credit_overheat:
            reasons.append("신용잔고 과열")
        if components.foreign_selling_consecutive:
            reasons.append("외국인 연속 순매도")
        if components.low_volume:
            reasons.append("거래량 위축")
        if components.high_put_call_ratio:
            reasons.append("Put/Call 비율 과열")

        limit = self.ma_config.market_macro_risk_score_limit
        detail = ", ".join(reasons) if reasons else "복합 요인"
        return (
            f"시장 리스크 스코어({risk_score:.1f})가 "
            f"한도({limit:.1f})를 초과 — {detail}"
        )

    # ─── Utility Methods ─────────────────────────────────────────────────

    def is_stock_in_leading_sector(
        self,
        stock_code: str,
        leading_sectors: list[str],
    ) -> bool:
        """특정 종목이 주도 섹터에 속하는지 확인합니다.

        주도 섹터 소속 여부는 포지션 사이징에 영향을 미칩니다:
        - 주도 섹터 소속: 정상 포지션 크기
        - 비주도 섹터: ``sector_mismatch_position_ratio``만큼 축소

        Args:
            stock_code: 종목 코드.
            leading_sectors: 주도 섹터 목록.

        Returns:
            bool: 주도 섹터 소속 여부.
        """
        stock_sector = self.ma_config.sector_map.get(stock_code, "기타")
        return stock_sector in leading_sectors

    def get_position_size_adjustment(
        self,
        stock_code: str,
        leading_sectors: list[str],
    ) -> float:
        """섹터 기반 포지션 크기 조정 비율을 반환합니다.

        Args:
            stock_code: 종목 코드.
            leading_sectors: 주도 섹터 목록.

        Returns:
            float: 포지션 크기 배수 (1.0 = 조정 없음).
        """
        if self.is_stock_in_leading_sector(stock_code, leading_sectors):
            return 1.0
        return self.ma_config.sector_mismatch_position_ratio
