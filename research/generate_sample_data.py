"""
StockPulse Research Layer — 합성 데이터 생성기

실제 KIS API 없이 파이프라인을 검증하기 위한 합성 15분봉 데이터를 생성합니다.
10개 종목 × 7개월 × 15분봉 데이터를 Parquet으로 저장합니다.

Accumulation, Markup, Distribution, Markdown 구간을 의도적으로 삽입하여
Wyckoff 판별 로직을 검증할 수 있도록 합니다.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import polars as pl

from schemas import ResearchConfig

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


# ─── Wyckoff 국면별 가격 생성기 ────────────────────────────────────────────────


def _generate_accumulation(
    n_bars: int,
    base_price: float,
    base_volume: int,
    rng: np.random.Generator,
) -> tuple[list[float], list[float], list[float], list[float], list[int]]:
    """
    매집(Accumulation) 국면: 좁은 범위 횡보 + 점진적 거래량 감소 후 급증 반등.
    """
    opens, highs, lows, closes, volumes = [], [], [], [], []
    price = base_price
    atr = base_price * 0.005  # 좁은 변동폭

    for i in range(n_bars):
        # 횡보 구간: 좁은 범위 진동
        change = rng.normal(0, atr * 0.3)
        price += change
        # 가격을 base_price 근처로 끌어당기는 mean reversion
        price += (base_price - price) * 0.05

        o = price + rng.normal(0, atr * 0.1)
        h = price + abs(rng.normal(0, atr * 0.5))
        l = price - abs(rng.normal(0, atr * 0.5))
        c = price + rng.normal(0, atr * 0.2)

        # 후반부에 Spring 시그널: 급격한 하락 후 반등 + 거래량 급증
        if i > n_bars * 0.8:
            vol_mult = 2.0 + rng.random() * 1.5  # 거래량 급증
            c = l + (h - l) * 0.8  # 종가가 고점 근처
        elif i > n_bars * 0.5:
            vol_mult = 0.5 + rng.random() * 0.3  # 거래량 감소
        else:
            vol_mult = 0.8 + rng.random() * 0.4

        opens.append(round(o, 2))
        highs.append(round(max(o, h, c), 2))
        lows.append(round(min(o, l, c), 2))
        closes.append(round(c, 2))
        volumes.append(int(base_volume * vol_mult))

    return opens, highs, lows, closes, volumes


def _generate_markup(
    n_bars: int,
    start_price: float,
    base_volume: int,
    rng: np.random.Generator,
) -> tuple[list[float], list[float], list[float], list[float], list[int]]:
    """
    상승 추세(Markup) 국면: Higher High, Higher Low 연속 + 상승 봉 거래량 우위.
    """
    opens, highs, lows, closes, volumes = [], [], [], [], []
    price = start_price
    atr = start_price * 0.01

    for i in range(n_bars):
        # 상승 트렌드
        change = abs(rng.normal(atr * 0.3, atr * 0.2))
        price += change

        o = price - rng.uniform(0, atr * 0.3)
        h = price + abs(rng.normal(atr * 0.3, atr * 0.2))
        l = price - abs(rng.normal(atr * 0.1, atr * 0.1))
        c = price + rng.normal(atr * 0.1, atr * 0.1)

        # 상승 봉 거래량 우위
        is_up = c > o
        vol_mult = (1.3 + rng.random() * 0.5) if is_up else (0.7 + rng.random() * 0.3)

        opens.append(round(o, 2))
        highs.append(round(max(o, h, c), 2))
        lows.append(round(min(o, l, c), 2))
        closes.append(round(c, 2))
        volumes.append(int(base_volume * vol_mult))

    return opens, highs, lows, closes, volumes


def _generate_distribution(
    n_bars: int,
    base_price: float,
    base_volume: int,
    rng: np.random.Generator,
) -> tuple[list[float], list[float], list[float], list[float], list[int]]:
    """
    분산(Distribution) 국면: 고점 근처 횡보 + 저항선 고거래량 음봉 + Upthrust.
    """
    opens, highs, lows, closes, volumes = [], [], [], [], []
    price = base_price
    atr = base_price * 0.006

    for i in range(n_bars):
        change = rng.normal(0, atr * 0.3)
        price += change
        price += (base_price - price) * 0.04  # mean reversion

        o = price + rng.normal(0, atr * 0.1)
        h = price + abs(rng.normal(0, atr * 0.5))
        l = price - abs(rng.normal(0, atr * 0.4))
        c = price + rng.normal(0, atr * 0.2)

        # 후반부에 Upthrust: 고점 돌파 후 급락 + 거래량 급증
        if i > n_bars * 0.75:
            vol_mult = 2.0 + rng.random() * 1.0
            h = price + atr * 1.5  # 고점 돌파
            c = l + (h - l) * 0.2  # 종가가 저점 근처 (음봉)
        elif i > n_bars * 0.4:
            vol_mult = 0.6 + rng.random() * 0.3
        else:
            vol_mult = 0.9 + rng.random() * 0.3

        opens.append(round(o, 2))
        highs.append(round(max(o, h, c), 2))
        lows.append(round(min(o, l, c), 2))
        closes.append(round(c, 2))
        volumes.append(int(base_volume * vol_mult))

    return opens, highs, lows, closes, volumes


def _generate_markdown(
    n_bars: int,
    start_price: float,
    base_volume: int,
    rng: np.random.Generator,
) -> tuple[list[float], list[float], list[float], list[float], list[int]]:
    """
    하락 추세(Markdown) 국면: Lower High, Lower Low 연속 + 하락 봉 거래량 우위.
    가격 하한선: 시작가의 30% (음수 방지).
    """
    opens, highs, lows, closes, volumes = [], [], [], [], []
    price = start_price
    atr = start_price * 0.005  # 하락 국면은 ATR을 좁게 설정
    price_floor = start_price * 0.30  # 최저 30%까지만 하락

    for i in range(n_bars):
        change = -abs(rng.normal(atr * 0.2, atr * 0.1))
        price = max(price + change, price_floor)

        o = price + rng.uniform(0, atr * 0.3)
        h = price + abs(rng.normal(atr * 0.1, atr * 0.1))
        l = max(price - abs(rng.normal(atr * 0.3, atr * 0.2)), price_floor * 0.95)
        c = max(price - rng.normal(atr * 0.1, atr * 0.1), price_floor * 0.95)

        is_down = c < o
        vol_mult = (1.3 + rng.random() * 0.5) if is_down else (0.7 + rng.random() * 0.3)

        opens.append(round(max(o, 1.0), 2))
        highs.append(round(max(o, h, c, 1.0), 2))
        lows.append(round(max(min(o, l, c), 1.0), 2))
        closes.append(round(max(c, 1.0), 2))
        volumes.append(int(base_volume * vol_mult))

    return opens, highs, lows, closes, volumes


# ─── 종목별 데이터 생성 ────────────────────────────────────────────────────────


def generate_stock_data(
    stock_code: str,
    months: int = 7,
    seed: int = 42,
    bars_per_day: int = 26,
    trading_days_per_month: int = 22,
    base_prices: dict[str, float] | None = None,
    default_base_price: float = 50_000,
    min_base_volume: int = 500_000,
    base_volume_range: int = 2_000_000,
) -> pl.DataFrame:
    """
    단일 종목의 합성 15분봉 데이터를 생성합니다.

    7개월 = Accumulation(~2개월) → Markup(~2개월) → Distribution(~1.5개월) → Markdown(~1.5개월)

    Parameters
    ----------
    stock_code : str — 종목 코드 (시드 변형에 사용)
    months : int — 생성할 개월 수
    seed : int — 랜덤 시드

    Returns
    -------
    pl.DataFrame — timestamp, open, high, low, close, volume 컬럼
    """
    # 종목별 고유 시드
    stock_seed = seed + int(stock_code) % 10000
    rng = np.random.default_rng(stock_seed)

    # 15분봉: 거래일 09:00~15:30, 하루 26봉
    total_days = trading_days_per_month * months
    total_bars = total_days * bars_per_day

    # 국면별 봉 수 분배
    accum_bars = int(total_bars * 0.28)   # ~2개월
    markup_bars = int(total_bars * 0.28)   # ~2개월
    dist_bars = int(total_bars * 0.22)     # ~1.5개월
    mdown_bars = total_bars - accum_bars - markup_bars - dist_bars

    # 종목별 기본 가격/거래량 (종목코드 기반 변형)
    configured_prices = base_prices or {}
    base_price = configured_prices.get(
        stock_code,
        default_base_price + rng.integers(0, int(default_base_price)),
    )
    base_volume = int(
        min_base_volume + rng.integers(0, base_volume_range)
    )

    # 국면별 데이터 생성
    all_o, all_h, all_l, all_c, all_v = [], [], [], [], []

    # 1. Accumulation
    o, h, l, c, v = _generate_accumulation(accum_bars, base_price, base_volume, rng)
    all_o.extend(o); all_h.extend(h); all_l.extend(l); all_c.extend(c); all_v.extend(v)

    # 2. Markup (시작가 = Accumulation 마지막 종가)
    start_p = all_c[-1] if all_c else base_price
    o, h, l, c, v = _generate_markup(markup_bars, start_p, base_volume, rng)
    all_o.extend(o); all_h.extend(h); all_l.extend(l); all_c.extend(c); all_v.extend(v)

    # 3. Distribution (기준가 = Markup 마지막 종가)
    peak_p = all_c[-1] if all_c else base_price * 1.3
    o, h, l, c, v = _generate_distribution(dist_bars, peak_p, base_volume, rng)
    all_o.extend(o); all_h.extend(h); all_l.extend(l); all_c.extend(c); all_v.extend(v)

    # 4. Markdown (시작가 = Distribution 마지막 종가)
    dist_end_p = all_c[-1] if all_c else peak_p
    o, h, l, c, v = _generate_markdown(mdown_bars, dist_end_p, base_volume, rng)
    all_o.extend(o); all_h.extend(h); all_l.extend(l); all_c.extend(c); all_v.extend(v)

    # 타임스탬프 생성 (2025-01-02 시작, 거래일 09:00~15:30)
    timestamps = _generate_timestamps(
        datetime(2025, 1, 2, 9, 0, 0),
        len(all_o),
        bars_per_day,
    )

    df = pl.DataFrame({
        "timestamp": timestamps,
        "open": pl.Series(all_o, dtype=pl.Float32),
        "high": pl.Series(all_h, dtype=pl.Float32),
        "low": pl.Series(all_l, dtype=pl.Float32),
        "close": pl.Series(all_c, dtype=pl.Float32),
        "volume": pl.Series(all_v, dtype=pl.Int64),
    })

    return df


def _generate_timestamps(
    start: datetime,
    n_bars: int,
    bars_per_day: int,
) -> list[datetime]:
    """거래일 기준 15분봉 타임스탬프를 생성합니다."""
    timestamps: list[datetime] = []
    current_date = start.replace(hour=9, minute=0, second=0, microsecond=0)
    bar_count = 0

    while bar_count < n_bars:
        # 주말 건너뛰기
        if current_date.weekday() >= 5:
            current_date += timedelta(days=1)
            current_date = current_date.replace(hour=9, minute=0)
            continue

        # 하루 봉 생성
        for intra in range(bars_per_day):
            if bar_count >= n_bars:
                break
            ts = current_date + timedelta(minutes=15 * intra)
            timestamps.append(ts)
            bar_count += 1

        # 다음 거래일
        current_date += timedelta(days=1)
        current_date = current_date.replace(hour=9, minute=0)

    return timestamps


# ─── 메인 실행 ─────────────────────────────────────────────────────────────────


def main() -> None:
    """합성 데이터를 생성하고 Parquet으로 저장합니다."""
    script_dir = Path(__file__).resolve().parent

    config_path = script_dir / "config.json"
    if not config_path.exists():
        logger.error(f"config.json을 찾을 수 없습니다: {config_path}")
        sys.exit(1)

    config = ResearchConfig.from_file(config_path)

    data_dir = script_dir / config.data_dir
    target_stocks = config.target_stocks

    if not target_stocks:
        logger.error("target_stocks가 비어 있습니다.")
        sys.exit(1)

    logger.info(f"합성 데이터 생성 시작: {len(target_stocks)}개 종목")

    for stock_code in target_stocks:
        stock_dir = data_dir / stock_code
        stock_dir.mkdir(parents=True, exist_ok=True)

        sample = config.sample_data
        df = generate_stock_data(
            stock_code,
            months=sample.months,
            seed=sample.seed,
            bars_per_day=sample.bars_per_day,
            trading_days_per_month=sample.trading_days_per_month,
            base_prices=sample.base_prices,
            default_base_price=sample.default_base_price,
            min_base_volume=sample.min_base_volume,
            base_volume_range=sample.base_volume_range,
        )

        parquet_path = stock_dir / f"{config.timeframe}.parquet"
        df.write_parquet(parquet_path)

        logger.info(
            f"  [{stock_code}] {len(df):,}개 봉 생성 → {parquet_path}"
        )

    logger.info("합성 데이터 생성 완료.")


if __name__ == "__main__":
    main()
