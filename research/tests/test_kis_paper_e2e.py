"""명시적으로 활성화한 경우에만 실행하는 KIS 모의투자 E2E."""

from __future__ import annotations

import os

import pytest

from live_engine.kis_paper import KISHttpTransport, KISPaperBroker
from live_engine.models import BrokerOrderStatus, OrderRequest, OrderSide


def test_kis_paper_submit_query_cancel_e2e():
    if os.environ.get("KIS_PAPER_E2E") != "1":
        pytest.skip("KIS_PAPER_E2E=1이 아니므로 모의투자 E2E를 실행하지 않습니다")
    required = {
        name: os.environ.get(name, "").strip()
        for name in (
            "KIS_APP_KEY",
            "KIS_APP_SECRET",
            "KIS_ACCOUNT_NUMBER",
            "KIS_ACCOUNT_PRODUCT_CODE",
            "KIS_PAPER_E2E_SYMBOL",
            "KIS_PAPER_E2E_LIMIT_PRICE",
        )
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        pytest.skip(f"KIS 모의투자 환경변수 누락: {', '.join(missing)}")

    broker = KISPaperBroker(
        transport=KISHttpTransport(
            app_key=required["KIS_APP_KEY"],
            app_secret=required["KIS_APP_SECRET"],
        ),
        account_number=required["KIS_ACCOUNT_NUMBER"],
        account_product_code=required["KIS_ACCOUNT_PRODUCT_CODE"],
        enable_order_submission=True,
    )
    import time
    order = broker.submit_order(
        OrderRequest(
            symbol=required["KIS_PAPER_E2E_SYMBOL"],
            side=OrderSide.BUY,
            quantity=1,
            order_type="limit",
            limit_price=float(required["KIS_PAPER_E2E_LIMIT_PRICE"]),
            idempotency_key="stockpulse-kis-paper-e2e",
        )
    )
    if order.status == BrokerOrderStatus.REJECTED:
        reason = order.rejection_reason or ""
        if "장종료" in reason or "주문시간" in reason or "영업일" in reason:
            pytest.skip(f"모의투자 거래 시간 외(장종료 등)로 인해 테스트를 건너뜁니다: {reason}")
        else:
            pytest.fail(f"주문이 거절되었습니다: {reason}")
            
    time.sleep(1.5)
    queried = broker.get_order(order.order_id)
    assert queried.status in {
        BrokerOrderStatus.SUBMITTED,
        BrokerOrderStatus.PARTIALLY_FILLED,
    }
    time.sleep(1.5)
    cancelled = broker.cancel_order(order.order_id)
    assert cancelled.status == BrokerOrderStatus.CANCELLED
