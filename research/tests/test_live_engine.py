from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import pytest

from live_engine.broker import FakeBroker
from live_engine.engine import PaperLiveEngine
from live_engine.kis_paper import KISPaperBroker
from live_engine.models import ExecutionMode, LiveFSMState
from live_engine.snapshot import SnapshotStore
from live_engine.strategy import validate_strategy_artifact
from pipeline import resolve_code_version
from schemas import (
    Direction,
    ResearchConfig,
    SignalEntry,
    StrategyConfig,
    WyckoffPhase,
)


def _strategy() -> StrategyConfig:
    payload = json.loads(
        (
            __import__("pathlib").Path("outputs")
            / "runs"
            / "46abefd7-98b5-44b3-8a29-91d844c78a17"
            / "strategy.json"
        ).read_text(encoding="utf-8")
    )
    payload["target_stocks"] = ["TEST"]
    payload["code_version"] = resolve_code_version()
    return StrategyConfig.model_validate(payload)


def _config() -> ResearchConfig:
    return ResearchConfig(
        target_stocks=["TEST"],
        market_analysis={
            "sector_map": {"TEST": "test"},
            "kospi_proxy_codes": ["TEST"],
        },
        wfo={
            "parameter_grid": [
                {
                    "stop_loss_atr_multiplier": 2.0,
                    "take_profit_atr_multiplier": 3.0,
                }
            ]
        },
    )


def _signal() -> SignalEntry:
    return SignalEntry(
        stock_code="TEST",
        direction=Direction.BULLISH,
        entry_price=100,
        stop_loss_price=95,
        take_profit_price=110,
        signal_strength=0.9,
        timestamp=datetime(2026, 6, 11, 9),
        pattern_name="test",
        wyckoff_phase=WyckoffPhase.MARKUP,
        market_risk_score=0,
        position_size_ratio=0.1,
    )


def _engine(broker, tmp_path=None):
    strategy = _strategy()
    store = (
        SnapshotStore(tmp_path / "snapshot.json")
        if tmp_path is not None
        else None
    )
    return PaperLiveEngine(
        strategy=strategy,
        research_config=_config(),
        broker=broker,
        symbol="TEST",
        expected_code_version=strategy.code_version,
        snapshot_store=store,
    )


def test_duplicate_signal_does_not_submit_duplicate_order():
    broker = FakeBroker()
    engine = _engine(broker)
    first = engine.submit_signal(_signal(), quantity=10, bar_index=1)
    second = engine.submit_signal(_signal(), quantity=10, bar_index=1)

    assert first == second
    assert len(broker.orders) == 1
    assert engine.snapshot.state == LiveFSMState.ORDER_SUBMITTED


def test_partial_fill_then_full_fill():
    broker = FakeBroker()
    engine = _engine(broker)
    order = engine.submit_signal(_signal(), quantity=10, bar_index=1)
    assert order is not None

    broker.fill(order.order_id, 4, 101)
    assert engine.poll() == LiveFSMState.PARTIALLY_FILLED
    broker.fill(order.order_id, 6, 102)
    assert engine.poll() == LiveFSMState.FILLED
    assert engine.snapshot.position is not None
    assert engine.snapshot.position.quantity == 10
    assert engine.snapshot.position.entry_price == pytest.approx(101.6)


def test_fake_broker_entry_and_exit_e2e():
    broker = FakeBroker()
    engine = _engine(broker)
    entry = engine.submit_signal(_signal(), quantity=10, bar_index=1)
    assert entry is not None
    broker.fill(entry.order_id, 10, 100)
    assert engine.poll() == LiveFSMState.FILLED

    bar = {
        "timestamp": datetime(2026, 6, 11, 9, 30),
        "open": 109,
        "high": 111,
        "low": 108,
        "close": 110,
        "volume": 1000,
    }
    assert engine.on_completed_bar(bar, bar_index=2) == LiveFSMState.EXIT_PENDING
    exit_order = broker.orders[-1]
    broker.fill(exit_order.order_id, 10, 110)

    assert engine.poll() == LiveFSMState.CLOSED
    assert broker.get_position("TEST") is None


def test_timeout_cancels_open_order():
    broker = FakeBroker()
    engine = _engine(broker)
    engine.submit_signal(_signal(), quantity=10, bar_index=1)
    bar = {
        "timestamp": datetime(2026, 6, 11, 9, 30),
        "open": 100,
        "high": 101,
        "low": 99,
        "close": 100,
        "volume": 1000,
    }

    state = engine.on_completed_bar(bar, bar_index=3)

    assert state == LiveFSMState.CANCELLED
    assert broker.orders[0].status.value == "cancelled"


def test_partial_fill_timeout_preserves_broker_position():
    broker = FakeBroker()
    engine = _engine(broker)
    order = engine.submit_signal(_signal(), quantity=10, bar_index=1)
    assert order is not None
    broker.fill(order.order_id, 4, 100)
    engine.poll()
    bar = {
        "timestamp": datetime(2026, 6, 11, 9, 30),
        "open": 100,
        "high": 101,
        "low": 99,
        "close": 100,
        "volume": 1000,
    }

    state = engine.on_completed_bar(bar, bar_index=3)

    assert state == LiveFSMState.FILLED
    assert engine.snapshot.position is not None
    assert engine.snapshot.position.quantity == 4


def test_rejection_moves_engine_to_error():
    broker = FakeBroker()
    broker.reject_next_order("rejected_by_test")
    engine = _engine(broker)

    engine.submit_signal(_signal(), quantity=10, bar_index=1)

    assert engine.snapshot.state == LiveFSMState.ERROR
    assert engine.snapshot.last_error == "rejected_by_test"


def test_restart_loads_snapshot_and_reconciles_partial_fill():
    tmp_path = Path("tests") / "_live_tmp" / str(uuid4())
    tmp_path.mkdir(parents=True)
    broker = FakeBroker()
    try:
        first = _engine(broker, tmp_path)
        order = first.submit_signal(_signal(), quantity=10, bar_index=1)
        assert order is not None
        broker.fill(order.order_id, 3, 100)

        restarted = _engine(broker, tmp_path)
        assert restarted.reconcile() == LiveFSMState.PARTIALLY_FILLED
        assert restarted.snapshot.active_order_id == order.order_id
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_strategy_version_and_real_mode_guards():
    strategy = _strategy()
    invalid_schema = strategy.model_copy(
        update={"schema_version": "999.0.0"}
    )
    with pytest.raises(ValueError, match="schema_version"):
        validate_strategy_artifact(
            invalid_schema,
            execution_mode=ExecutionMode.PAPER,
            expected_code_version=strategy.code_version,
        )
    with pytest.raises(ValueError, match="code_version"):
        validate_strategy_artifact(
            strategy,
            execution_mode=ExecutionMode.PAPER,
            expected_code_version="unsupported",
        )
    with pytest.raises(ValueError, match="simulation strategy"):
        validate_strategy_artifact(
            strategy,
            execution_mode=ExecutionMode.REAL,
            expected_code_version=strategy.code_version,
        )


def test_health_and_readiness_do_not_enable_live_trading():
    engine = _engine(FakeBroker())

    assert engine.health()["status"] == "ok"
    assert engine.health()["live_trading_enabled"] is False
    assert engine.readiness()["ready"] is True


def test_disabled_kis_broker_is_healthy_but_not_ready():
    class NoopTransport:
        def request(self, *args, **kwargs):
            raise AssertionError("disabled broker must not call transport")

    strategy = _strategy()
    engine = PaperLiveEngine(
        strategy=strategy,
        research_config=_config(),
        broker=KISPaperBroker(
            transport=NoopTransport(),
            account_number="12345678",
            account_product_code="01",
        ),
        symbol="TEST",
        expected_code_version=strategy.code_version,
    )

    assert engine.health()["status"] == "ok"
    assert engine.readiness()["ready"] is False
    assert engine.readiness()["order_submission_enabled"] is False
