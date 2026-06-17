"""Broker 상태를 명시적으로 추적하는 Paper Live FSM."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

from core.signals import evaluate_exit_conditions
from live_engine.broker import Broker
from live_engine.models import (
    BrokerOrder,
    BrokerOrderStatus,
    EnginePosition,
    EngineSnapshot,
    ExecutionMode,
    LiveFSMState,
    OrderRequest,
    OrderSide,
)
from live_engine.snapshot import SnapshotStore
from live_engine.operational import (
    DeploymentEnvironment,
    OperationalStore,
)
from live_engine.strategy import (
    load_active_deployment_strategy,
    validate_strategy_artifact,
)
from schemas import Direction, OHLCVBar, ResearchConfig, SignalEntry, StrategyConfig


class PaperLiveEngine:
    def __init__(
        self,
        *,
        strategy: StrategyConfig,
        research_config: ResearchConfig,
        broker: Broker,
        symbol: str,
        expected_code_version: str,
        snapshot_store: SnapshotStore | None = None,
        execution_mode: ExecutionMode = ExecutionMode.PAPER,
        operational_store: OperationalStore | None = None,
        deployment_id: str | None = None,
        deployment_environment: DeploymentEnvironment | None = None,
        engine_id: str | None = None,
        broker_name: str | None = None,
    ) -> None:
        self.strategy = validate_strategy_artifact(
            strategy,
            execution_mode=execution_mode,
            expected_code_version=expected_code_version,
        )
        if symbol not in strategy.target_stocks:
            raise ValueError(f"strategy does not target {symbol}")
        self.config = research_config
        self.broker = broker
        self.snapshot_store = snapshot_store
        self.operational_store = operational_store
        self.deployment_id = deployment_id
        self.deployment_environment = deployment_environment
        self.engine_id = engine_id or f"{symbol}-{execution_mode.value}"
        self.broker_name = broker_name or type(broker).__name__
        if operational_store is not None and (
            deployment_id is None or deployment_environment is None
        ):
            raise ValueError(
                "operational store requires deployment id and environment"
            )
        self.snapshot = EngineSnapshot(
            strategy_run_id=strategy.run_id,
            symbol=symbol,
            updated_at=datetime.now(timezone.utc),
        )
        if snapshot_store is not None and snapshot_store.exists():
            restored = snapshot_store.load()
            if (
                restored.strategy_run_id != strategy.run_id
                or restored.symbol != symbol
            ):
                raise ValueError("snapshot strategy or symbol mismatch")
            self.snapshot = restored
        self._last_persisted_state = self.snapshot.state
        self._last_market_price: float | None = None
        self._pending_error_code: str | None = None

    @classmethod
    def from_active_deployment(
        cls,
        *,
        research_config: ResearchConfig,
        broker: Broker,
        symbol: str,
        expected_code_version: str,
        operational_store: OperationalStore,
        deployment_environment: DeploymentEnvironment,
        artifact_root: str | Path,
        snapshot_store: SnapshotStore | None = None,
        execution_mode: ExecutionMode = ExecutionMode.PAPER,
        engine_id: str | None = None,
        broker_name: str | None = None,
    ) -> "PaperLiveEngine":
        deployment = operational_store.get_active_deployment(
            deployment_environment
        )
        strategy = load_active_deployment_strategy(
            deployment,
            artifact_root=artifact_root,
            execution_mode=execution_mode,
            expected_code_version=expected_code_version,
        )
        engine = cls(
            strategy=strategy,
            research_config=research_config,
            broker=broker,
            symbol=symbol,
            expected_code_version=expected_code_version,
            snapshot_store=snapshot_store,
            execution_mode=execution_mode,
            operational_store=operational_store,
            deployment_id=deployment.deployment_id,
            deployment_environment=deployment_environment,
            engine_id=engine_id,
            broker_name=broker_name,
        )
        engine.reconcile()
        engine._heartbeat()
        return engine

    def submit_signal(
        self,
        signal: SignalEntry,
        *,
        quantity: float,
        bar_index: int,
    ) -> BrokerOrder | None:
        if signal.stock_code != self.snapshot.symbol:
            raise ValueError("signal symbol mismatch")
        key = self._entry_key(signal)
        if key in self.snapshot.processed_idempotency_keys:
            return (
                self.broker.get_order(self.snapshot.active_order_id)
                if self.snapshot.active_order_id
                and self.snapshot.active_idempotency_key == key
                else None
            )
        if self.snapshot.state not in {
            LiveFSMState.IDLE,
            LiveFSMState.CLOSED,
            LiveFSMState.CANCELLED,
        }:
            return None

        self.snapshot.state = LiveFSMState.SIGNAL_DETECTED
        self.snapshot.entry_signal = signal
        self._persist()
        side = (
            OrderSide.BUY
            if signal.direction == Direction.BULLISH
            else OrderSide.SELL
        )
        try:
            order = self.broker.submit_order(
                OrderRequest(
                    symbol=signal.stock_code,
                    side=side,
                    quantity=quantity,
                    idempotency_key=key,
                )
            )
        except Exception as exc:
            self.snapshot.state = LiveFSMState.ERROR
            self.snapshot.last_error = str(exc)
            self._pending_error_code = "order_submission_failure"
            self._persist()
            raise
        self.snapshot.processed_idempotency_keys.append(key)
        self.snapshot.active_order_id = order.order_id
        self.snapshot.active_order_purpose = "entry"
        self.snapshot.active_idempotency_key = key
        self.snapshot.submitted_bar_index = bar_index
        self._apply_order_status(order)
        return order

    def poll(self) -> LiveFSMState:
        if self.snapshot.active_order_id is None:
            return self.snapshot.state
        order = self.broker.get_order(self.snapshot.active_order_id)
        self._apply_order_status(order)
        return self.snapshot.state

    def on_completed_bar(
        self,
        bar: OHLCVBar | dict,
        *,
        bar_index: int,
        is_complete: bool = True,
    ) -> LiveFSMState:
        if not is_complete:
            return self.snapshot.state
        normalized = (
            bar if isinstance(bar, OHLCVBar) else OHLCVBar.model_validate(bar)
        )
        self._last_market_price = float(normalized.close)
        if (
            self.snapshot.last_processed_bar_index is not None
            and bar_index <= self.snapshot.last_processed_bar_index
        ):
            return self.snapshot.state
        self.snapshot.last_processed_bar_index = bar_index

        if self.snapshot.state in {
            LiveFSMState.ORDER_SUBMITTED,
            LiveFSMState.PARTIALLY_FILLED,
        }:
            submitted = self.snapshot.submitted_bar_index
            if (
                submitted is not None
                and bar_index - submitted
                > self.strategy.exit_rules.order_timeout_bars
                and self.snapshot.active_order_id is not None
            ):
                order = self.broker.cancel_order(
                    self.snapshot.active_order_id
                )
                self._apply_order_status(order)
                return self.snapshot.state
            self.poll()

        if (
            self.snapshot.state == LiveFSMState.FILLED
            and self.snapshot.position is not None
        ):
            payload = normalized.model_dump(mode="python")
            payload["bar_idx"] = bar_index
            reason = evaluate_exit_conditions(
                payload,
                self.snapshot.position.model_dump(mode="python"),
                self.config,
            )
            if reason is not None:
                self._submit_exit(reason, bar_index)
        self._persist()
        self._heartbeat()
        return self.snapshot.state

    def reconcile(self) -> LiveFSMState:
        if self.snapshot.active_order_id is not None:
            try:
                return self.poll()
            except KeyError:
                pass
        broker_position = self.broker.get_position(self.snapshot.symbol)
        if broker_position is not None and self.snapshot.entry_signal is not None:
            self.snapshot.position = self._position_from_fill(
                broker_position.quantity,
                broker_position.average_price,
            )
            self.snapshot.state = LiveFSMState.FILLED
            self._clear_active_order()
        elif self.snapshot.state not in {
            LiveFSMState.IDLE,
            LiveFSMState.CLOSED,
            LiveFSMState.CANCELLED,
        }:
            self.snapshot.state = LiveFSMState.ERROR
            self.snapshot.last_error = "broker reconciliation found no order or position"
            self._pending_error_code = "reconciliation_failure"
        self._persist()
        self._reconcile_operational_position(broker_position)
        self._heartbeat()
        return self.snapshot.state

    def health(self) -> dict[str, str | bool]:
        return {
            "status": "ok" if self.snapshot.state != LiveFSMState.ERROR else "error",
            "state": self.snapshot.state.value,
            "live_trading_enabled": False,
        }

    def readiness(self) -> dict[str, str | bool]:
        broker_enabled = bool(
            getattr(self.broker, "enable_order_submission", True)
        )
        ready = (
            self.snapshot.state != LiveFSMState.ERROR
            and broker_enabled
        )
        return {
            "status": "ready" if ready else "not_ready",
            "ready": ready,
            "broker": type(self.broker).__name__,
            "order_submission_enabled": broker_enabled,
        }

    def _submit_exit(self, reason: str, bar_index: int) -> None:
        position = self.snapshot.position
        if position is None:
            return
        side = (
            OrderSide.SELL
            if position.direction == Direction.BULLISH
            else OrderSide.BUY
        )
        key = (
            f"{self.snapshot.strategy_run_id}:{position.symbol}:"
            f"exit:{bar_index}:{reason}"
        )
        order = self.broker.submit_order(
            OrderRequest(
                symbol=position.symbol,
                side=side,
                quantity=position.quantity,
                idempotency_key=key,
            )
        )
        self.snapshot.processed_idempotency_keys.append(key)
        self.snapshot.active_order_id = order.order_id
        self.snapshot.active_order_purpose = "exit"
        self.snapshot.active_idempotency_key = key
        self.snapshot.submitted_bar_index = bar_index
        self.snapshot.state = LiveFSMState.EXIT_PENDING
        self._apply_order_status(order)

    def _apply_order_status(self, order: BrokerOrder) -> None:
        purpose = self.snapshot.active_order_purpose
        if order.status == BrokerOrderStatus.SUBMITTED:
            self.snapshot.state = (
                LiveFSMState.EXIT_PENDING
                if purpose == "exit"
                else LiveFSMState.ORDER_SUBMITTED
            )
        elif order.status == BrokerOrderStatus.PARTIALLY_FILLED:
            self.snapshot.state = LiveFSMState.PARTIALLY_FILLED
        elif order.status == BrokerOrderStatus.FILLED:
            if purpose == "exit":
                self.snapshot.state = LiveFSMState.CLOSED
                self.snapshot.position = None
            else:
                self.snapshot.position = self._position_from_fill(
                    order.filled_quantity,
                    order.average_fill_price or 0,
                )
                self.snapshot.state = LiveFSMState.FILLED
            self._clear_active_order()
        elif order.status == BrokerOrderStatus.CANCELLED:
            if purpose == "entry" and order.filled_quantity > 0:
                self.snapshot.position = self._position_from_fill(
                    order.filled_quantity,
                    order.average_fill_price or 0,
                )
                self.snapshot.state = LiveFSMState.FILLED
            elif purpose == "exit" and order.filled_quantity > 0:
                broker_position = self.broker.get_position(
                    self.snapshot.symbol
                )
                if broker_position is None:
                    self.snapshot.position = None
                    self.snapshot.state = LiveFSMState.CLOSED
                elif self.snapshot.position is not None:
                    self.snapshot.position = (
                        self.snapshot.position.model_copy(
                            update={
                                "quantity": abs(broker_position.quantity),
                            }
                        )
                    )
                    self.snapshot.state = LiveFSMState.FILLED
            else:
                self.snapshot.state = LiveFSMState.CANCELLED
            self._clear_active_order()
        elif order.status == BrokerOrderStatus.REJECTED:
            self.snapshot.state = LiveFSMState.ERROR
            self.snapshot.last_error = order.rejection_reason or "order rejected"
            self._pending_error_code = "order_rejected"
            self._clear_active_order()
        self._reconcile_operational_order(order)
        self._persist()
        self._heartbeat()

    def _position_from_fill(
        self,
        quantity: float,
        price: float,
    ) -> EnginePosition:
        signal = self.snapshot.entry_signal
        if signal is None:
            raise ValueError("entry signal is missing")
        return EnginePosition(
            symbol=signal.stock_code,
            direction=signal.direction,
            quantity=abs(quantity),
            entry_price=price,
            stop_loss=signal.stop_loss_price,
            take_profit=signal.take_profit_price,
            entry_bar_idx=self.snapshot.submitted_bar_index or 0,
            signal_strength=signal.signal_strength,
        )

    def _entry_key(self, signal: SignalEntry) -> str:
        raw = (
            f"{self.strategy.run_id}|{signal.stock_code}|"
            f"{signal.direction.value}|{signal.timestamp.isoformat()}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _clear_active_order(self) -> None:
        self.snapshot.active_order_id = None
        self.snapshot.active_order_purpose = None
        self.snapshot.active_idempotency_key = None
        self.snapshot.submitted_bar_index = None

    def _persist(self) -> None:
        previous_state = self._last_persisted_state
        self.snapshot.updated_at = datetime.now(timezone.utc)
        if self.snapshot_store is not None:
            self.snapshot_store.save(self.snapshot)
        if self.operational_store is not None and self.deployment_id is not None:
            if previous_state != self.snapshot.state:
                event_type = (
                    "error"
                    if self.snapshot.state == LiveFSMState.ERROR
                    else "fsm_transition"
                )
                self.operational_store.record_event(
                    deployment_id=self.deployment_id,
                    engine_id=self.engine_id,
                    symbol=self.snapshot.symbol,
                    event_type=event_type,
                    from_state=previous_state.value,
                    to_state=self.snapshot.state.value,
                    error_code=(
                        self._pending_error_code or "engine_error"
                        if event_type == "error"
                        else None
                    ),
                    message=(
                        self.snapshot.last_error
                        if event_type == "error"
                        else None
                    ),
                    payload={},
                )
                self._pending_error_code = None
        self._last_persisted_state = self.snapshot.state

    def _reconcile_operational_order(self, order: BrokerOrder) -> None:
        if self.operational_store is None or self.deployment_id is None:
            return
        self.operational_store.reconcile_order(
            deployment_id=self.deployment_id,
            broker=self.broker_name,
            order=order,
        )
        position = self.broker.get_position(self.snapshot.symbol)
        self._reconcile_operational_position(
            position,
            idempotency_key=(
                f"{order.request.idempotency_key}:position"
            ),
        )

    def _reconcile_operational_position(
        self,
        position,
        *,
        idempotency_key: str | None = None,
    ) -> None:
        if self.operational_store is None or self.deployment_id is None:
            return
        self.operational_store.reconcile_position(
            deployment_id=self.deployment_id,
            broker=self.broker_name,
            symbol=self.snapshot.symbol,
            position=position,
            idempotency_key=(
                idempotency_key
                or f"{self.deployment_id}:{self.snapshot.symbol}:reconcile"
            ),
        )

    def _heartbeat(self) -> None:
        if (
            self.operational_store is None
            or self.deployment_id is None
            or self.deployment_environment is None
        ):
            return
        details = {
            "symbol": self.snapshot.symbol,
            "strategy_run_id": self.snapshot.strategy_run_id,
        }
        if self._last_market_price is not None:
            details["last_price"] = self._last_market_price
        self.operational_store.heartbeat(
            deployment_id=self.deployment_id,
            environment=self.deployment_environment,
            engine_id=self.engine_id,
            state=self.snapshot.state.value,
            broker=self.broker_name,
            details=details,
        )
