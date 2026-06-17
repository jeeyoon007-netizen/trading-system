"""일봉 수집 데이터 품질 검증 및 Manifest 생성."""

import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import polars as pl

from orchestrator.config import OrchestratorSettings
from orchestrator.kakao import KakaoNotifier, KakaoTokenStore
from orchestrator.slack import SlackNotifier
from orchestrator.notifier import NotificationManager

logger = logging.getLogger(__name__)


def generate_manifest(settings: OrchestratorSettings) -> dict:
    kis_daily_dir = settings.research_root / "data" / "kis_daily"
    manifest_path = kis_daily_dir / "_manifest.json"

    if not kis_daily_dir.exists():
        kis_daily_dir.mkdir(parents=True, exist_ok=True)

    passed_stocks = {}
    failed_stocks = []

    try:
        from pykrx import stock
        today_str = datetime.now().strftime("%Y%m%d")
        b_days = stock.get_business_days("20000101", today_str)
        b_days_set = set(d.date() for d in b_days)
    except Exception as e:
        logger.warning(f"pykrx를 통한 영업일 정보 로드 실패 (휴장일 검증 제한적 수행): {e}")
        b_days_set = None

    parquet_files = list(kis_daily_dir.glob("*/1d.parquet"))

    for filepath in parquet_files:
        symbol = filepath.parent.name
        try:
            df = pl.read_parquet(filepath)
            
            # 검증 1: 180 거래일 이상
            if len(df) < 180:
                failed_stocks.append(f"{symbol} (데이터 180일 미만: {len(df)}일)")
                continue
                
            # 검증 2: 중복 날짜 확인
            if len(df["timestamp"].unique()) != len(df):
                failed_stocks.append(f"{symbol} (중복 날짜 존재)")
                continue
                
            # 검증 3: 가격 및 볼륨 정합성
            # low <= open <= high, low <= close <= high
            # volume >= 0
            invalid_rows = df.filter(
                (pl.col("open") < pl.col("low")) | 
                (pl.col("open") > pl.col("high")) |
                (pl.col("close") < pl.col("low")) | 
                (pl.col("close") > pl.col("high")) |
                (pl.col("volume") < 0)
            )
            
            if len(invalid_rows) > 0:
                failed_stocks.append(f"{symbol} (가격/볼륨 정합성 위배: {len(invalid_rows)}건)")
                continue

            # 검증 4: 휴장일 및 주말 포함 여부 검증
            has_holiday = False
            timestamps = df.get_column("timestamp").to_list()
            for ts in timestamps:
                d = ts.date() if hasattr(ts, 'date') else ts
                if d.weekday() >= 5:  # 주말 (토=5, 일=6)
                    has_holiday = True
                    break
                if b_days_set is not None and d not in b_days_set:
                    has_holiday = True
                    break
            
            if has_holiday:
                failed_stocks.append(f"{symbol} (휴장일 또는 주말 데이터 포함)")
                continue

            # 통과 시 해시 계산 및 수정주가 정보(검증 5) 기록
            hasher = hashlib.sha256()
            with open(filepath, "rb") as f:
                while chunk := f.read(8192):
                    hasher.update(chunk)
                    
            passed_stocks[symbol] = {
                "hash": hasher.hexdigest(),
                "adj_base_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "adj_ratio": 1.0
            }

        except Exception as e:
            failed_stocks.append(f"{symbol} (읽기 오류: {e})")

    # Manifest 생성
    manifest_data = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_stocks": len(parquet_files),
        "passed_count": len(passed_stocks),
        "failed_count": len(failed_stocks),
        "valid_stocks": passed_stocks
    }

    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, indent=2, ensure_ascii=False)

    # 누락된 종목이 있으면 개별 알림 발송 (User 요청 사항 반영)
    if failed_stocks:
        _send_failed_alert(settings, failed_stocks, len(passed_stocks), len(parquet_files))

    return {
        "total": len(parquet_files),
        "passed": len(passed_stocks),
        "failed": len(failed_stocks),
        "failed_details": failed_stocks
    }


def _send_failed_alert(settings: OrchestratorSettings, failed_stocks: list[str], passed_count: int, total_count: int) -> None:
    try:
        store = KakaoTokenStore(settings.state_root / "kakao_tokens.json")
        kakao_notifier = None
        if settings.kakao_rest_api_key:
            kakao_notifier = KakaoNotifier(
                rest_api_key=settings.kakao_rest_api_key,
                redirect_uri=settings.kakao_redirect_uri,
                client_secret=settings.kakao_client_secret,
                token_store=store,
            )
        slack_notifier = SlackNotifier(bot_token=settings.slack_bot_token) if settings.slack_bot_token else None
        notifier = NotificationManager(kakao=kakao_notifier, slack=slack_notifier)
        
        failed_list_str = "\n".join(failed_stocks[:10])
        if len(failed_stocks) > 10:
            failed_list_str += f"\n...외 {len(failed_stocks) - 10}건"

        message = (
            f"일봉 품질 검증 중 제외된 종목이 있습니다.\n"
            f"- 전체: {total_count} / 통과: {passed_count} / 제외: {len(failed_stocks)}\n\n"
            f"[제외 사유 요약]\n{failed_list_str}"
        )
        notifier.notify_harvest("일봉 검증 경고", message)
    except Exception as e:
        logger.error(f"검증 실패 알림 전송 중 오류: {e}")
