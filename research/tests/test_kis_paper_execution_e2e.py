"""KIS 모의투자 실거래 시간 체결 및 잔고 동기화 E2E 테스트."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import pytest

from live_engine.kis_paper import KISHttpTransport, KISPaperBroker
from live_engine.models import (
    BrokerOrderStatus,
    ExecutionMode,
    LiveFSMState,
)
from live_engine.engine import PaperLiveEngine
from live_engine.operational import DeploymentEnvironment, SupabaseOperationalStore
from schemas import Direction, SignalEntry, StrategyConfig, ResearchConfig

KST = ZoneInfo("Asia/Seoul")


def is_market_open(now: datetime | None = None) -> bool:
    """한국 시장 개장 시간 (평일 09:00 ~ 15:30) 여부 판별."""
    if now is None:
        now = datetime.now(KST)
    if now.weekday() >= 5:  # 토, 일
        return False
    market_open = now.replace(hour=9, minute=0, second=0, microsecond=0)
    market_close = now.replace(hour=15, minute=30, second=0, microsecond=0)
    return market_open <= now <= market_close


def get_required_env() -> dict[str, str]:
    from orchestrator.config import load_selective_env
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    load_selective_env(root / ".env")
    load_selective_env(root / ".env.paper")

    required = {
        name: os.environ.get(name, "").strip()
        for name in (
            "KIS_APP_KEY",
            "KIS_APP_SECRET",
            "KIS_ACCOUNT_NUMBER",
            "KIS_ACCOUNT_PRODUCT_CODE",
            "KIS_PAPER_E2E_SYMBOL",
            "SUPABASE_URL",
            "SUPABASE_SERVICE_ROLE_KEY",  # Or another key with write access
        )
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        pytest.skip(f"E2E 환경변수 누락: {', '.join(missing)}")
    return required


def _check_supabase_view(url: str, apikey: str, view: str, query: dict[str, str]) -> list[dict]:
    endpoint = f"{url.rstrip('/')}/rest/v1/{view}?{urlencode(query)}"
    request = Request(
        endpoint,
        headers={
            "apikey": apikey,
            "authorization": f"Bearer {apikey}",
            "content-type": "application/json",
        },
    )
    with urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def test_kis_paper_execution_flow():
    if os.environ.get("KIS_PAPER_E2E") != "1":
        pytest.skip("KIS_PAPER_E2E=1이 아니므로 모의투자 E2E를 실행하지 않습니다")
    
    env = get_required_env()
    
    # 1. 공통 연결 검증
    transport = KISHttpTransport(
        app_key=env["KIS_APP_KEY"],
        app_secret=env["KIS_APP_SECRET"],
    )
    broker = KISPaperBroker(
        transport=transport,
        account_number=env["KIS_ACCOUNT_NUMBER"],
        account_product_code=env["KIS_ACCOUNT_PRODUCT_CODE"],
        enable_order_submission=True,
    )
    
    store = SupabaseOperationalStore(
        url=env["SUPABASE_URL"],
        api_key=env["SUPABASE_SERVICE_ROLE_KEY"],
    )

    symbol = env["KIS_PAPER_E2E_SYMBOL"]
    now = datetime.now(KST)

    if not is_market_open(now):
        # 장외 시간 (Dry-Run 모드)
        print("\n=== [Dry-Run] 장외 시간 연결성 검증 ===")
        # KIS 잔고 조회 (토큰 발급 테스트 포함)
        balance = broker.get_position(symbol)
        print(f"잔고 조회 성공: {balance}")

        # Supabase 연동 확인 (하트비트만 전송)
        test_engine_id = f"test-e2e-dryrun-{int(now.timestamp())}"
        try:
            store.heartbeat(
                deployment_id="dryrun-deployment",
                environment=DeploymentEnvironment.PAPER,
                engine_id=test_engine_id,
                state="dry_run",
                broker="KISPaperBroker",
                details={"symbol": symbol, "message": "Dry-run connectivity test"},
            )
            print("Supabase 하트비트 전송 성공")
        except Exception as e:
            pytest.fail(f"Supabase 연결 실패: {e}")

        # 카카오 알림 테스트 (store.on_alert 활용)
        if store.on_alert:
            store.on_alert(
                "[StockPulse E2E]",
                f"장외 시간 연결성 테스트 성공\n시간: {now.isoformat()}"
            )
            print("카카오 알림 테스트 발송 요청 성공")
        else:
            print("카카오 알림 설정 누락 (on_alert 없음)")
            
        return  # 장외 시간 테스트는 여기서 종료

    # 장내 시간 (E2E 거래 모드)
    print("\n=== [E2E] 실제 장내 시간 모의투자 거래 검증 ===")
    
    # 가상의 Active Deployment ID를 하나 준비하거나, 직접 값을 넣습니다.
    # 안전을 위해 E2E 전용 ID 생성
    deployment_id = f"e2e-test-deployment-{int(now.timestamp())}"
    engine_id = f"{symbol}-paper-e2e"

    strategy = StrategyConfig(
        run_id="e2e-test-run",
        target_stocks=[symbol],
        exit_rules={"take_profit": 0.05, "stop_loss": 0.05, "order_timeout_bars": 10},
    )
    research_config = ResearchConfig(execution={"mode": "paper"})
    
    engine = PaperLiveEngine(
        strategy=strategy,
        research_config=research_config,
        broker=broker,
        symbol=symbol,
        expected_code_version="N/A",  # E2E 테스트 시 bypass
        execution_mode=ExecutionMode.PAPER,
        operational_store=store,
        deployment_id=deployment_id,
        deployment_environment=DeploymentEnvironment.PAPER,
        engine_id=engine_id,
    )
    
    # 기존에 혹시 열려있는 포지션이 있는지 정리 (가정)
    engine.reconcile()

    # 1주 매수 시그널 제출
    signal = SignalEntry(
        timestamp=now,
        stock_code=symbol,
        direction=Direction.BULLISH,
        signal_strength=0.9,
        stop_loss_price=1000.0,
        take_profit_price=99999.0,
    )
    print(f"매수 시그널 발생: {symbol} 1주")
    order = engine.submit_signal(signal, quantity=1, bar_index=1)
    assert order is not None
    assert engine.snapshot.state in {LiveFSMState.ORDER_SUBMITTED, LiveFSMState.PARTIALLY_FILLED, LiveFSMState.FILLED}

    # 체결 대기 루프
    max_wait = 180  # 최대 3분 대기
    filled = False
    for i in range(max_wait):
        state = engine.poll()
        if state in {LiveFSMState.FILLED, LiveFSMState.CLOSED}:
            filled = True
            break
        elif state == LiveFSMState.ERROR:
            pytest.fail(f"엔진 에러 발생: {engine.snapshot.last_error}")
        time.sleep(1)

    if not filled:
        # 체결 안 되면 취소
        if engine.snapshot.active_order_id:
            broker.cancel_order(engine.snapshot.active_order_id)
        pytest.fail("제한 시간 내 매수 체결이 완료되지 않았습니다.")
    
    print("매수 주문 체결 완료!")
    engine.reconcile()
    
    # 1주가 정확히 들어왔는지 확인
    assert engine.snapshot.position is not None
    assert engine.snapshot.position.quantity >= 1

    # 대시보드 뷰(Supabase) 데이터 확인
    time.sleep(2)  # DB 반영 대기
    events = _check_supabase_view(
        env["SUPABASE_URL"],
        env["SUPABASE_SERVICE_ROLE_KEY"],
        "dashboard_engine_events",
        {"environment": "eq.paper", "engine_id": f"eq.{engine_id}", "limit": "5", "order": "created_at.desc"}
    )
    assert any(e.get("to_state") == LiveFSMState.FILLED.value for e in events), "체결 FSM 이벤트가 대시보드 뷰에 없습니다."

    positions = _check_supabase_view(
        env["SUPABASE_URL"],
        env["SUPABASE_SERVICE_ROLE_KEY"],
        "dashboard_positions",
        {"environment": "eq.paper", "symbol": f"eq.{symbol}"}
    )
    assert positions, "대시보드 뷰에 포지션 데이터가 없습니다."
    print("Supabase 대시보드 데이터 동기화 확인 완료.")

    # 청산 시그널 강제 발생
    print("포지션 강제 청산 (매도)")
    engine._submit_exit("e2e_test_exit", bar_index=2)
    
    # 매도 체결 대기 루프
    sell_filled = False
    for i in range(max_wait):
        state = engine.poll()
        if state == LiveFSMState.CLOSED:
            sell_filled = True
            break
        elif state == LiveFSMState.ERROR:
            pytest.fail(f"엔진 에러 발생: {engine.snapshot.last_error}")
        time.sleep(1)
        
    if not sell_filled:
        pytest.fail("제한 시간 내 매도 체결이 완료되지 않았습니다.")

    print("매도 체결 및 포지션 정리 완료!")
    engine.reconcile()
    assert engine.snapshot.position is None
    
    print("E2E 테스트 시나리오 성공적으로 종료.")
