from __future__ import annotations

from live_engine.kis_paper import KISPaperBroker
from live_engine.models import (
    BrokerOrderStatus,
    OrderRequest,
    OrderSide,
)


class FakeTransport:
    def __init__(self):
        self.calls = []
        self.filled = 0

    def request(self, method, path, tr_id, *, params=None, body=None):
        self.calls.append((method, path, tr_id, params, body))
        if path.endswith("/order-cash"):
            return {
                "rt_cd": "0",
                "output": {
                    "ODNO": "12345",
                    "KRX_FWDG_ORD_ORGNO": "99999",
                },
            }
        if path.endswith("/inquire-daily-ccld"):
            return {
                "rt_cd": "0",
                "output1": [
                    {
                        "odno": "12345",
                        "ord_qty": "10",
                        "tot_ccld_qty": str(self.filled),
                        "rmn_qty": str(10 - self.filled),
                        "avg_prvs": "70000",
                    }
                ],
            }
        if path.endswith("/order-rvsecncl"):
            return {"rt_cd": "0", "output": {"ODNO": "12345"}}
        if path.endswith("/inquire-balance"):
            return {
                "rt_cd": "0",
                "output1": [
                    {
                        "pdno": "005930",
                        "hldg_qty": str(self.filled),
                        "pchs_avg_pric": "70000",
                    }
                ],
            }
        raise AssertionError(path)


def _broker(transport, *, enabled=True):
    return KISPaperBroker(
        transport=transport,
        account_number="12345678",
        account_product_code="01",
        enable_order_submission=enabled,
    )


def test_kis_paper_order_query_cancel_contract():
    transport = FakeTransport()
    broker = _broker(transport)
    request = OrderRequest(
        symbol="005930",
        side=OrderSide.BUY,
        quantity=10,
        idempotency_key="test-key",
    )

    order = broker.submit_order(request)
    assert order.order_id == "12345"
    assert transport.calls[0][2] == "VTTC0012U"
    assert broker.submit_order(request).order_id == "12345"
    assert len([call for call in transport.calls if call[1].endswith("order-cash")]) == 1

    transport.filled = 4
    queried = broker.get_order(order.order_id)
    assert queried.status == BrokerOrderStatus.PARTIALLY_FILLED
    assert queried.filled_quantity == 4
    assert broker.get_position("005930").quantity == 4

    cancelled = broker.cancel_order(order.order_id)
    assert cancelled.status == BrokerOrderStatus.CANCELLED
    assert transport.calls[-1][2] == "VTTC0013U"


def test_kis_paper_order_submission_is_disabled_by_default():
    broker = _broker(FakeTransport(), enabled=False)
    request = OrderRequest(
        symbol="005930",
        side=OrderSide.BUY,
        quantity=1,
        idempotency_key="disabled",
    )

    try:
        broker.submit_order(request)
    except RuntimeError as exc:
        assert "disabled by default" in str(exc)
    else:
        raise AssertionError("disabled KIS paper broker submitted an order")
