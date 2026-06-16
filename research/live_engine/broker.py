"""Broker 계약과 결정론적 FakeBroker."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol

from live_engine.models import (
    BrokerOrder,
    BrokerOrderStatus,
    BrokerPosition,
    OrderRequest,
    OrderSide,
)


class Broker(Protocol):
    def submit_order(self, request: OrderRequest) -> BrokerOrder: ...

    def get_order(self, order_id: str) -> BrokerOrder: ...

    def cancel_order(self, order_id: str) -> BrokerOrder: ...

    def list_open_orders(self) -> list[BrokerOrder]: ...

    def get_position(self, symbol: str) -> BrokerPosition | None: ...


class FakeBroker:
    """테스트가 체결 순서를 직접 제어하는 결정론적 broker."""

    def __init__(self) -> None:
        self._orders: dict[str, BrokerOrder] = {}
        self._idempotency: dict[str, str] = {}
        self._positions: dict[str, BrokerPosition] = {}
        self._sequence = 0
        self._next_rejection: str | None = None

    def reject_next_order(self, reason: str = "fake_rejection") -> None:
        self._next_rejection = reason

    def submit_order(self, request: OrderRequest) -> BrokerOrder:
        existing_id = self._idempotency.get(request.idempotency_key)
        if existing_id is not None:
            return self._orders[existing_id]

        self._sequence += 1
        order_id = f"FAKE-{self._sequence:06d}"
        now = datetime.now(timezone.utc)
        status = BrokerOrderStatus.SUBMITTED
        rejection_reason = None
        if self._next_rejection is not None:
            status = BrokerOrderStatus.REJECTED
            rejection_reason = self._next_rejection
            self._next_rejection = None
        order = BrokerOrder(
            order_id=order_id,
            request=request,
            status=status,
            rejection_reason=rejection_reason,
            submitted_at=now,
            updated_at=now,
        )
        self._orders[order_id] = order
        self._idempotency[request.idempotency_key] = order_id
        return order

    def get_order(self, order_id: str) -> BrokerOrder:
        try:
            return self._orders[order_id]
        except KeyError as exc:
            raise KeyError(f"unknown broker order: {order_id}") from exc

    def cancel_order(self, order_id: str) -> BrokerOrder:
        order = self.get_order(order_id)
        if order.status in {
            BrokerOrderStatus.FILLED,
            BrokerOrderStatus.CANCELLED,
            BrokerOrderStatus.REJECTED,
        }:
            return order
        updated = order.model_copy(
            update={
                "status": BrokerOrderStatus.CANCELLED,
                "updated_at": datetime.now(timezone.utc),
            }
        )
        self._orders[order_id] = updated
        return updated

    def fill(
        self,
        order_id: str,
        quantity: float,
        price: float,
    ) -> BrokerOrder:
        order = self.get_order(order_id)
        if order.status not in {
            BrokerOrderStatus.SUBMITTED,
            BrokerOrderStatus.PARTIALLY_FILLED,
        }:
            raise ValueError(f"order cannot be filled from {order.status.value}")
        remaining = order.request.quantity - order.filled_quantity
        if quantity <= 0 or quantity > remaining + 1e-9:
            raise ValueError("fill quantity exceeds remaining quantity")

        total_filled = order.filled_quantity + quantity
        previous_notional = (
            order.filled_quantity * (order.average_fill_price or 0.0)
        )
        average_price = (previous_notional + quantity * price) / total_filled
        status = (
            BrokerOrderStatus.FILLED
            if abs(total_filled - order.request.quantity) <= 1e-9
            else BrokerOrderStatus.PARTIALLY_FILLED
        )
        updated = order.model_copy(
            update={
                "status": status,
                "filled_quantity": total_filled,
                "average_fill_price": average_price,
                "updated_at": datetime.now(timezone.utc),
            }
        )
        self._orders[order_id] = updated
        self._apply_fill(updated.request, quantity, price)
        return updated

    def list_open_orders(self) -> list[BrokerOrder]:
        return [
            order
            for order in self._orders.values()
            if order.status
            in {
                BrokerOrderStatus.SUBMITTED,
                BrokerOrderStatus.PARTIALLY_FILLED,
            }
        ]

    def get_position(self, symbol: str) -> BrokerPosition | None:
        position = self._positions.get(symbol)
        if position is None or abs(position.quantity) <= 1e-9:
            return None
        return position

    @property
    def orders(self) -> list[BrokerOrder]:
        return list(self._orders.values())

    def _apply_fill(
        self,
        request: OrderRequest,
        quantity: float,
        price: float,
    ) -> None:
        signed = quantity if request.side == OrderSide.BUY else -quantity
        current = self._positions.get(request.symbol)
        if current is None:
            self._positions[request.symbol] = BrokerPosition(
                symbol=request.symbol,
                quantity=signed,
                average_price=price,
            )
            return

        new_quantity = current.quantity + signed
        if abs(new_quantity) <= 1e-9:
            self._positions.pop(request.symbol, None)
            return
        if current.quantity * signed > 0:
            total = abs(current.quantity) + abs(signed)
            average = (
                abs(current.quantity) * current.average_price
                + abs(signed) * price
            ) / total
        else:
            average = current.average_price
        self._positions[request.symbol] = BrokerPosition(
            symbol=request.symbol,
            quantity=new_quantity,
            average_price=average,
        )
