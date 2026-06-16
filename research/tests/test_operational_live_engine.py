from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from live_engine.broker import FakeBroker
from live_engine.engine import PaperLiveEngine
from live_engine.models import LiveFSMState
from live_engine.operational import (
    ActiveDeployment,
    ApprovalStatus,
    DeploymentEnvironment,
    DeploymentStatus,
    MemoryOperationalStore,
)
from live_engine.snapshot import SnapshotStore
from pipeline import resolve_code_version
from schemas import Direction, ResearchConfig, SignalEntry, WyckoffPhase
from schemas import OHLCVBar


def _artifact(tmp_path: Path) -> tuple[Path, dict]:
    source = (
        Path("outputs")
        / "runs"
        / "46abefd7-98b5-44b3-8a29-91d844c78a17"
        / "strategy.json"
    )
    payload = json.loads(source.read_text(encoding="utf-8"))
    payload["target_stocks"] = ["TEST"]
    payload["code_version"] = resolve_code_version()
    payload["market_data_mode"] = "simulation"
    target = tmp_path / "strategies" / "test" / "strategy.json"
    target.parent.mkdir(parents=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return target, payload


def _deployment(root: Path, artifact: Path, payload: dict) -> ActiveDeployment:
    return ActiveDeployment(
        deployment_id=str(uuid4()),
        environment=DeploymentEnvironment.PAPER,
        status=DeploymentStatus.ACTIVE,
        strategy_version_id=str(uuid4()),
        run_id=payload["run_id"],
        artifact_path=artifact.relative_to(root).as_posix(),
        sha256=hashlib.sha256(artifact.read_bytes()).hexdigest(),
        schema_version=payload["schema_version"],
        code_version=payload["code_version"],
        market_data_mode=payload["market_data_mode"],
        research_gate_passed=False,
        approval_status=ApprovalStatus.PENDING,
    )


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


def test_active_deployment_hash_mismatch_refuses_startup():
    tmp_path = Path("tests") / "_operational_tmp" / str(uuid4())
    tmp_path.mkdir(parents=True)
    try:
        artifact, payload = _artifact(tmp_path)
        deployment = _deployment(tmp_path, artifact, payload)
        store = MemoryOperationalStore(
            deployment.model_copy(update={"sha256": "0" * 64})
        )

        with pytest.raises(ValueError, match="hash mismatch"):
            PaperLiveEngine.from_active_deployment(
                research_config=_config(),
                broker=FakeBroker(),
                symbol="TEST",
                expected_code_version=payload["code_version"],
                operational_store=store,
                deployment_environment=DeploymentEnvironment.PAPER,
                artifact_root=tmp_path,
            )
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_restart_reconciles_database_orders_fills_and_broker_position():
    tmp_path = Path("tests") / "_operational_tmp" / str(uuid4())
    tmp_path.mkdir(parents=True)
    try:
        artifact, payload = _artifact(tmp_path)
        store = MemoryOperationalStore(
            _deployment(tmp_path, artifact, payload)
        )
        broker = FakeBroker()
        snapshot = SnapshotStore(tmp_path / "snapshot.json")

        first = PaperLiveEngine.from_active_deployment(
            research_config=_config(),
            broker=broker,
            symbol="TEST",
            expected_code_version=payload["code_version"],
            operational_store=store,
            deployment_environment=DeploymentEnvironment.PAPER,
            artifact_root=tmp_path,
            snapshot_store=snapshot,
            engine_id="paper-test",
        )
        order = first.submit_signal(_signal(), quantity=10, bar_index=1)
        assert order is not None
        broker.fill(order.order_id, 4, 100)

        restarted = PaperLiveEngine.from_active_deployment(
            research_config=_config(),
            broker=broker,
            symbol="TEST",
            expected_code_version=payload["code_version"],
            operational_store=store,
            deployment_environment=DeploymentEnvironment.PAPER,
            artifact_root=tmp_path,
            snapshot_store=snapshot,
            engine_id="paper-test",
        )

        assert restarted.snapshot.state == LiveFSMState.PARTIALLY_FILLED
        stored_order = store.orders[
            ("FakeBroker", order.request.idempotency_key)
        ]
        assert stored_order["broker_order_id"] == order.order_id
        assert stored_order["filled_quantity"] == 4
        assert sum(fill["quantity"] for fill in store.fills.values()) == 4
        assert store.positions[("FakeBroker", "TEST")]["quantity"] == 4
        assert store.heartbeats["paper-test"]["state"] == "PARTIALLY_FILLED"
        assert {event["event_type"] for event in store.events} <= {
            "fsm_transition",
            "error",
        }

        broker.fill(order.order_id, 6, 102)
        assert restarted.poll() == LiveFSMState.FILLED
        assert store.orders[
            ("FakeBroker", order.request.idempotency_key)
        ]["filled_quantity"] == 10
        assert sum(fill["quantity"] for fill in store.fills.values()) == 10
        assert store.positions[("FakeBroker", "TEST")]["quantity"] == 10
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_production_deployment_requires_approval_and_live_market_data():
    tmp_path = Path("tests") / "_operational_tmp" / str(uuid4())
    tmp_path.mkdir(parents=True)
    try:
        artifact, payload = _artifact(tmp_path)
        deployment = _deployment(tmp_path, artifact, payload).model_copy(
            update={
                "environment": DeploymentEnvironment.PRODUCTION,
                "research_gate_passed": True,
                "approval_status": ApprovalStatus.APPROVED,
                "approved_by": "approver@example.com",
                "approved_at": datetime.now(timezone.utc),
            }
        )
        store = MemoryOperationalStore(deployment)

        with pytest.raises(ValueError, match="not eligible"):
            PaperLiveEngine.from_active_deployment(
                research_config=_config(),
                broker=FakeBroker(),
                symbol="TEST",
                expected_code_version=payload["code_version"],
                operational_store=store,
                deployment_environment=DeploymentEnvironment.PRODUCTION,
                artifact_root=tmp_path,
            )
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_completed_bar_records_last_price_in_heartbeat():
    tmp_path = Path("tests") / "_operational_tmp" / str(uuid4())
    tmp_path.mkdir(parents=True)
    try:
        artifact, payload = _artifact(tmp_path)
        store = MemoryOperationalStore(
            _deployment(tmp_path, artifact, payload)
        )
        engine = PaperLiveEngine.from_active_deployment(
            research_config=_config(),
            broker=FakeBroker(),
            symbol="TEST",
            expected_code_version=payload["code_version"],
            operational_store=store,
            deployment_environment=DeploymentEnvironment.PAPER,
            artifact_root=tmp_path,
            engine_id="paper-price-test",
        )

        engine.on_completed_bar(
            OHLCVBar(
                timestamp=datetime(2026, 6, 11, 9, tzinfo=timezone.utc),
                open=100,
                high=105,
                low=99,
                close=104,
                volume=1000,
            ),
            bar_index=1,
        )

        assert store.heartbeats["paper-price-test"]["details"]["last_price"] == 104
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_rejected_order_and_reconciliation_failure_use_distinct_error_codes():
    tmp_path = Path("tests") / "_operational_tmp" / str(uuid4())
    tmp_path.mkdir(parents=True)
    try:
        artifact, payload = _artifact(tmp_path)
        store = MemoryOperationalStore(
            _deployment(tmp_path, artifact, payload)
        )
        broker = FakeBroker()
        broker.reject_next_order("paper broker rejected")
        engine = PaperLiveEngine.from_active_deployment(
            research_config=_config(),
            broker=broker,
            symbol="TEST",
            expected_code_version=payload["code_version"],
            operational_store=store,
            deployment_environment=DeploymentEnvironment.PAPER,
            artifact_root=tmp_path,
            engine_id="paper-error-test",
        )

        engine.submit_signal(_signal(), quantity=1, bar_index=1)
        assert store.events[-1]["error_code"] == "order_rejected"

        engine.snapshot.state = LiveFSMState.ORDER_SUBMITTED
        engine.snapshot.active_order_id = "missing-order"
        engine.snapshot.entry_signal = None
        engine._last_persisted_state = LiveFSMState.ORDER_SUBMITTED
        engine.reconcile()
        assert store.events[-1]["error_code"] == "reconciliation_failure"
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)
