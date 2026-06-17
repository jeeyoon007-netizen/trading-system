"""
StockPulse Research Layer — 기술적 지표 계산 엔진

Polars 네이티브 연산으로 MFI, ATR, ADX, 피벗 레벨, 이동평균을 계산합니다.
모든 함수는 pl.DataFrame 입력 → 지표 컬럼이 추가된 pl.DataFrame 반환.
사이드이펙트 없음.
"""

from __future__ import annotations

import polars as pl


# ─── MFI (Money Flow Index) ────────────────────────────────────────────────────


def compute_mfi(df: pl.DataFrame, period: int = 14) -> pl.DataFrame:
    """
    Money Flow Index를 계산합니다.

    MFI = 100 − (100 / (1 + Money Flow Ratio))
    Money Flow Ratio = Σ(Positive MF) / Σ(Negative MF)  over rolling window
    Raw Money Flow = Typical Price × Volume
    Typical Price = (High + Low + Close) / 3

    Parameters
    ----------
    df : pl.DataFrame — open, high, low, close, volume 컬럼 필수
    period : int — MFI 계산 기간 (기본 14)

    Returns
    -------
    pl.DataFrame — 'mfi' 컬럼이 추가된 DataFrame
    """
    return (
        df
        .with_columns(
            ((pl.col("high") + pl.col("low") + pl.col("close")) / 3.0)
            .alias("_tp"),
        )
        .with_columns(
            (pl.col("_tp") * pl.col("volume").cast(pl.Float64)).alias("_raw_mf"),
            pl.col("_tp").diff().alias("_tp_diff"),
        )
        .with_columns(
            pl.when(pl.col("_tp_diff") > 0)
            .then(pl.col("_raw_mf"))
            .otherwise(0.0)
            .alias("_pos_mf"),
            pl.when(pl.col("_tp_diff") < 0)
            .then(pl.col("_raw_mf"))
            .otherwise(0.0)
            .alias("_neg_mf"),
        )
        .with_columns(
            pl.col("_pos_mf")
            .rolling_sum(window_size=period)
            .alias("_pos_sum"),
            pl.col("_neg_mf")
            .rolling_sum(window_size=period)
            .alias("_neg_sum"),
        )
        .with_columns(
            (
                100.0
                - 100.0
                / (
                    1.0
                    + pl.col("_pos_sum")
                    / pl.col("_neg_sum").clip(lower_bound=1e-10)
                )
            ).alias("mfi"),
        )
        .drop(["_tp", "_raw_mf", "_tp_diff", "_pos_mf", "_neg_mf", "_pos_sum", "_neg_sum"])
    )


# ─── ATR (Average True Range) ─────────────────────────────────────────────────


def compute_atr(df: pl.DataFrame, period: int = 14) -> pl.DataFrame:
    """
    Average True Range를 계산합니다.

    True Range = max(H − L, |H − prev_C|, |L − prev_C|)
    ATR = rolling mean of True Range

    Parameters
    ----------
    df : pl.DataFrame — high, low, close 컬럼 필수
    period : int — ATR 계산 기간 (기본 14)

    Returns
    -------
    pl.DataFrame — 'atr' 컬럼이 추가된 DataFrame
    """
    return (
        df
        .with_columns(
            pl.col("close").shift(1).alias("_prev_close"),
        )
        .with_columns(
            pl.max_horizontal(
                pl.col("high") - pl.col("low"),
                (pl.col("high") - pl.col("_prev_close")).abs(),
                (pl.col("low") - pl.col("_prev_close")).abs(),
            ).alias("_true_range"),
        )
        .with_columns(
            pl.col("_true_range")
            .rolling_mean(window_size=period)
            .alias("atr"),
        )
        .drop(["_prev_close", "_true_range"])
    )


# ─── ADX (Average Directional Index) ──────────────────────────────────────────


def compute_adx(df: pl.DataFrame, period: int = 14) -> pl.DataFrame:
    """
    Average Directional Index (+DI, -DI, ADX)를 계산합니다.

    +DM = max(H − prev_H, 0) if (H − prev_H) > (prev_L − L), else 0
    -DM = max(prev_L − L, 0) if (prev_L − L) > (H − prev_H), else 0
    Smoothed via rolling mean
    +DI = 100 × smoothed(+DM) / smoothed(TR)
    -DI = 100 × smoothed(-DM) / smoothed(TR)
    DX = 100 × |+DI − -DI| / (+DI + -DI)
    ADX = rolling mean of DX

    Parameters
    ----------
    df : pl.DataFrame — high, low, close 컬럼 필수
    period : int — ADX 계산 기간 (기본 14)

    Returns
    -------
    pl.DataFrame — 'plus_di', 'minus_di', 'adx' 컬럼이 추가된 DataFrame
    """
    return (
        df
        .with_columns(
            pl.col("high").shift(1).alias("_prev_high"),
            pl.col("low").shift(1).alias("_prev_low"),
            pl.col("close").shift(1).alias("_prev_close_adx"),
        )
        .with_columns(
            (pl.col("high") - pl.col("_prev_high")).alias("_up_move"),
            (pl.col("_prev_low") - pl.col("low")).alias("_down_move"),
            pl.max_horizontal(
                pl.col("high") - pl.col("low"),
                (pl.col("high") - pl.col("_prev_close_adx")).abs(),
                (pl.col("low") - pl.col("_prev_close_adx")).abs(),
            ).alias("_tr_adx"),
        )
        .with_columns(
            # +DM: up_move > down_move 이고 up_move > 0
            pl.when(
                (pl.col("_up_move") > pl.col("_down_move"))
                & (pl.col("_up_move") > 0)
            )
            .then(pl.col("_up_move"))
            .otherwise(0.0)
            .alias("_plus_dm"),
            # -DM: down_move > up_move 이고 down_move > 0
            pl.when(
                (pl.col("_down_move") > pl.col("_up_move"))
                & (pl.col("_down_move") > 0)
            )
            .then(pl.col("_down_move"))
            .otherwise(0.0)
            .alias("_minus_dm"),
        )
        .with_columns(
            pl.col("_plus_dm").rolling_mean(window_size=period).alias("_smooth_plus_dm"),
            pl.col("_minus_dm").rolling_mean(window_size=period).alias("_smooth_minus_dm"),
            pl.col("_tr_adx").rolling_mean(window_size=period).alias("_smooth_tr"),
        )
        .with_columns(
            (100.0 * pl.col("_smooth_plus_dm") / pl.col("_smooth_tr").clip(lower_bound=1e-10))
            .alias("plus_di"),
            (100.0 * pl.col("_smooth_minus_dm") / pl.col("_smooth_tr").clip(lower_bound=1e-10))
            .alias("minus_di"),
        )
        .with_columns(
            (
                100.0
                * (pl.col("plus_di") - pl.col("minus_di")).abs()
                / (pl.col("plus_di") + pl.col("minus_di")).clip(lower_bound=1e-10)
            ).alias("_dx"),
        )
        .with_columns(
            pl.col("_dx").rolling_mean(window_size=period).alias("adx"),
        )
        .drop([
            "_prev_high", "_prev_low", "_prev_close_adx",
            "_up_move", "_down_move", "_tr_adx",
            "_plus_dm", "_minus_dm",
            "_smooth_plus_dm", "_smooth_minus_dm", "_smooth_tr",
            "_dx",
        ])
    )


# ─── 이동평균 ─────────────────────────────────────────────────────────────────


def compute_moving_averages(
    df: pl.DataFrame,
    short_period: int = 5,
    long_period: int = 20,
) -> pl.DataFrame:
    """
    단기/장기 이동평균 및 골든/데드크로스 신호를 계산합니다.

    Parameters
    ----------
    df : pl.DataFrame — close 컬럼 필수
    short_period : int — 단기 MA 기간 (기본 5)
    long_period : int — 장기 MA 기간 (기본 20)

    Returns
    -------
    pl.DataFrame — 'ma_short', 'ma_long', 'ma_cross' 컬럼이 추가된 DataFrame
        ma_cross: 1 = 골든크로스, -1 = 데드크로스, 0 = 없음
    """
    return (
        df
        .with_columns(
            pl.col("close").rolling_mean(window_size=short_period).alias("ma_short"),
            pl.col("close").rolling_mean(window_size=long_period).alias("ma_long"),
        )
        .with_columns(
            (pl.col("ma_short") - pl.col("ma_long")).alias("_ma_diff"),
        )
        .with_columns(
            pl.col("_ma_diff").shift(1).alias("_prev_ma_diff"),
        )
        .with_columns(
            pl.when(
                (pl.col("_prev_ma_diff") < 0) & (pl.col("_ma_diff") >= 0)
            )
            .then(pl.lit(1))
            .when(
                (pl.col("_prev_ma_diff") >= 0) & (pl.col("_ma_diff") < 0)
            )
            .then(pl.lit(-1))
            .otherwise(pl.lit(0))
            .alias("ma_cross"),
        )
        .drop(["_ma_diff", "_prev_ma_diff"])
    )


# ─── 피벗 포인트 기반 지지/저항 ─────────────────────────────────────────────


def compute_pivot_levels(
    df: pl.DataFrame,
    lookback: int = 20,
    min_touches: int = 3,
    atr_tolerance: float = 0.5,
) -> pl.DataFrame:
    """
    피벗 포인트 기반으로 지지/저항 레벨을 탐지합니다.

    직전 lookback 봉 내에서 min_touches 이상 터치된 가격대를
    유효 지지/저항으로 판정합니다.

    Parameters
    ----------
    df : pl.DataFrame — high, low, close, atr 컬럼 필수
    lookback : int — 분석 구간 (기본 20)
    min_touches : int — 유효 판정 최소 터치 횟수 (기본 3)
    atr_tolerance : float — ATR 배수 기반 허용 오차 (기본 0.5)

    Returns
    -------
    pl.DataFrame — 'support_level', 'resistance_level', 'dist_to_support_atr',
                   'dist_to_resistance_atr' 컬럼이 추가된 DataFrame
    """
    highs = df["high"].to_list()
    lows = df["low"].to_list()
    closes = df["close"].to_list()
    atrs = df["atr"].to_list() if "atr" in df.columns else [1.0] * len(df)

    support_levels: list[float | None] = []
    resistance_levels: list[float | None] = []
    dist_support: list[float | None] = []
    dist_resistance: list[float | None] = []

    for i in range(len(df)):
        if i < lookback or atrs[i] is None:
            support_levels.append(None)
            resistance_levels.append(None)
            dist_support.append(None)
            dist_resistance.append(None)
            continue

        current_atr = atrs[i] if atrs[i] else 1.0
        tol = current_atr * atr_tolerance
        current_close = closes[i]

        # 윈도우 내 저점/고점 수집
        window_lows = lows[i - lookback : i]
        window_highs = highs[i - lookback : i]

        # 지지선 탐색: 현재가보다 낮은 저점들 중 클러스터링
        best_support = _find_level(
            [l for l in window_lows if l < current_close],
            tol,
            min_touches,
        )

        # 저항선 탐색: 현재가보다 높은 고점들 중 클러스터링
        best_resistance = _find_level(
            [h for h in window_highs if h > current_close],
            tol,
            min_touches,
        )

        support_levels.append(best_support)
        resistance_levels.append(best_resistance)

        if best_support is not None and current_atr > 0:
            dist_support.append((current_close - best_support) / current_atr)
        else:
            dist_support.append(None)

        if best_resistance is not None and current_atr > 0:
            dist_resistance.append((best_resistance - current_close) / current_atr)
        else:
            dist_resistance.append(None)

    return df.with_columns(
        pl.Series("support_level", support_levels, dtype=pl.Float64),
        pl.Series("resistance_level", resistance_levels, dtype=pl.Float64),
        pl.Series("dist_to_support_atr", dist_support, dtype=pl.Float64),
        pl.Series("dist_to_resistance_atr", dist_resistance, dtype=pl.Float64),
    )


def _find_level(
    prices: list[float],
    tolerance: float,
    min_touches: int,
) -> float | None:
    """가격 리스트에서 tolerance 이내 클러스터 중 min_touches 이상인 레벨을 반환."""
    if not prices:
        return None

    sorted_prices = sorted(prices)
    best_level: float | None = None
    best_count = 0

    for anchor in sorted_prices:
        count = sum(1 for p in sorted_prices if abs(p - anchor) <= tolerance)
        if count >= min_touches and count > best_count:
            cluster = [p for p in sorted_prices if abs(p - anchor) <= tolerance]
            best_level = sum(cluster) / len(cluster)
            best_count = count

    return best_level


# ─── 거래량 분석 보조 ─────────────────────────────────────────────────────────


def compute_volume_metrics(df: pl.DataFrame, lookback: int = 20) -> pl.DataFrame:
    """
    거래량 관련 보조 지표를 계산합니다.

    Parameters
    ----------
    df : pl.DataFrame — close, volume 컬럼 필수
    lookback : int — 평균 거래량 계산 구간

    Returns
    -------
    pl.DataFrame — 'vol_ma', 'vol_ratio', 'is_up_bar' 컬럼이 추가된 DataFrame
    """
    return (
        df
        .with_columns(
            pl.col("volume").cast(pl.Float64)
            .rolling_mean(window_size=lookback)
            .alias("vol_ma"),
            (pl.col("close") > pl.col("open")).alias("is_up_bar"),
        )
        .with_columns(
            (
                pl.col("volume").cast(pl.Float64)
                / pl.col("vol_ma").clip(lower_bound=1.0)
            ).alias("vol_ratio"),
        )
    )


# ─── 전체 지표 일괄 계산 ──────────────────────────────────────────────────────


def compute_all_indicators(
    df: pl.DataFrame,
    mfi_period: int = 14,
    atr_period: int = 14,
    adx_period: int = 14,
    ma_short: int = 5,
    ma_long: int = 20,
    vol_lookback: int = 20,
) -> pl.DataFrame:
    """
    모든 기술적 지표를 일괄 계산합니다.

    Parameters
    ----------
    df : pl.DataFrame — timestamp, open, high, low, close, volume 컬럼 필수

    Returns
    -------
    pl.DataFrame — 모든 지표 컬럼이 추가된 DataFrame
    """
    result = df
    result = compute_atr(result, period=atr_period)
    result = compute_mfi(result, period=mfi_period)
    result = compute_adx(result, period=adx_period)
    result = compute_moving_averages(result, short_period=ma_short, long_period=ma_long)
    result = compute_volume_metrics(result, lookback=vol_lookback)
    result = compute_pivot_levels(result, lookback=vol_lookback)
    return result
