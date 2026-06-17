"""Paper Live Engine 내부 계약."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import Field

from schemas import Direction, FSMState, SignalEntry, StrictBaseModel


class ExecutionMode(str, Enum):
    PAPER = "paper"
    REAL = "real"


LiveFSMState = FSMState


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class BrokerOrderStatus(str, Enum):
    SUBMITTED = "submitted"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


class OrderRequest(StrictBaseModel):
    symbol: str
    side: OrderSide
    quantity: float = Field(gt=0)
    idempotency_key: str = Field(min_length=1)
    order_type: Literal["market", "limit"] = "market"
    limit_price: float | None = Field(default=None, gt=0)


class BrokerOrder(StrictBaseModel):
    order_id: str
    request: OrderRequest
    status: BrokerOrderStatus
    filled_quantity: float = Field(default=0, ge=0)
    average_fill_price: float | None = Field(default=None, gt=0)
    rejection_reason: str | None = None
    submitted_at: datetime
    updated_at: datetime


class BrokerPosition(StrictBaseModel):
    symbol: str
    quantity: float
    average_price: float = Field(gt=0)


class EnginePosition(StrictBaseModel):
    symbol: str
    direction: Direction
    quantity: float = Field(gt=0)
    entry_price: float = Field(gt=0)
    stop_loss: float = Field(gt=0)
    take_profit: float = Field(gt=0)
    entry_bar_idx: int = Field(ge=0)
    signal_strength: float = Field(ge=0, le=1)


class EngineSnapshot(StrictBaseModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    strategy_run_id: str
    symbol: str
    state: LiveFSMState = LiveFSMState.IDLE
    active_order_id: str | None = None
    active_order_purpose: Literal["entry", "exit"] | None = None
    active_idempotency_key: str | None = None
    processed_idempotency_keys: list[str] = Field(default_factory=list)
    entry_signal: SignalEntry | None = None
    position: EnginePosition | None = None
    submitted_bar_index: int | None = None
    last_processed_bar_index: int | None = None
    last_error: str | None = None
    updated_at: datetime
