"""운영 배포와 거래 상태 저장 계약."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Protocol, Callable
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pydantic import Field

from live_engine.models import BrokerOrder, BrokerPosition, BrokerOrderStatus
from schemas import StrictBaseModel


class DeploymentEnvironment(str, Enum):
    DEVELOPMENT = "development"
    PAPER = "paper"
    PRODUCTION = "production"


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class DeploymentStatus(str, Enum):
    PENDING = "pending"
    ACTIVE = "active"
    INACTIVE = "inactive"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"


class ActiveDeployment(StrictBaseModel):
    deployment_id: str
    environment: DeploymentEnvironment
    status: DeploymentStatus
    strategy_version_id: str
    run_id: str
    artifact_path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    schema_version: str
    code_version: str
    market_data_mode: str
    research_gate_passed: bool
    approval_status: ApprovalStatus
    approved_by: str | None = None
    approved_at: datetime | None = None


class OperationalStore(Protocol):
    def get_active_deployment(
        self,
        environment: DeploymentEnvironment,
    ) -> ActiveDeployment: ...

    def reconcile_order(
        self,
        *,
        deployment_id: str,
        broker: str,
        order: BrokerOrder,
    ) -> None: ...

    def reconcile_position(
        self,
        *,
        deployment_id: str,
        broker: str,
        symbol: str,
        position: BrokerPosition | None,
        idempotency_key: str,
    ) -> None: ...

    def record_event(
        self,
        *,
        deployment_id: str,
        engine_id: str,
        symbol: str,
        event_type: str,
        from_state: str | None,
        to_state: str | None,
        error_code: str | None,
        message: str | None,
        payload: dict[str, Any],
    ) -> None: ...

    def heartbeat(
        self,
        *,
        deployment_id: str,
        environment: DeploymentEnvironment,
        engine_id: str,
        state: str,
        broker: str,
        details: dict[str, Any],
    ) -> None: ...


class MemoryOperationalStore:
    """운영 동기화와 재시작 테스트를 위한 결정론적 저장소."""

    def __init__(self, active: ActiveDeployment) -> None:
        self.active = active
        self.orders: dict[tuple[str, str], dict[str, Any]] = {}
        self.fills: dict[tuple[str, str], dict[str, Any]] = {}
        self.positions: dict[tuple[str, str], dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.heartbeats: dict[str, dict[str, Any]] = {}

    def get_active_deployment(
        self,
        environment: DeploymentEnvironment,
    ) -> ActiveDeployment:
        if self.active.environment != environment:
            raise LookupError(f"active deployment not found for {environment.value}")
        if self.active.status != DeploymentStatus.ACTIVE:
            raise LookupError(f"deployment is not active: {self.active.status.value}")
        return self.active

    def reconcile_order(
        self,
        *,
        deployment_id: str,
        broker: str,
        order: BrokerOrder,
    ) -> None:
        key = (broker, order.request.idempotency_key)
        existing = self.orders.get(key)
        previous_filled = float(existing["filled_quantity"]) if existing else 0.0
        self.orders[key] = {
            "deployment_id": deployment_id,
            "broker": broker,
            "broker_order_id": order.order_id,
            "idempotency_key": order.request.idempotency_key,
            "symbol": order.request.symbol,
            "status": order.status.value,
            "filled_quantity": order.filled_quantity,
            "average_fill_price": order.average_fill_price,
        }
        fill_delta = order.filled_quantity - previous_filled
        if fill_delta > 0 and order.average_fill_price is not None:
            fill_key = (
                broker,
                f"{order.request.idempotency_key}:fill:{order.filled_quantity}",
            )
            self.fills.setdefault(
                fill_key,
                {
                    "deployment_id": deployment_id,
                    "broker": broker,
                    "broker_fill_id": (
                        f"{order.order_id}:{order.filled_quantity}"
                    ),
                    "idempotency_key": fill_key[1],
                    "quantity": fill_delta,
                    "price": order.average_fill_price,
                },
            )

    def reconcile_position(
        self,
        *,
        deployment_id: str,
        broker: str,
        symbol: str,
        position: BrokerPosition | None,
        idempotency_key: str,
    ) -> None:
        self.positions[(broker, symbol)] = {
            "deployment_id": deployment_id,
            "broker": broker,
            "broker_position_id": f"{broker}:{symbol}",
            "idempotency_key": idempotency_key,
            "symbol": symbol,
            "quantity": 0 if position is None else position.quantity,
            "average_price": None if position is None else position.average_price,
            "status": "closed" if position is None else "open",
        }

    def record_event(self, **event: Any) -> None:
        if event["event_type"] not in {"fsm_transition", "error"}:
            raise ValueError("only FSM transitions and errors may be stored")
        self.events.append(event)

    def heartbeat(self, **heartbeat: Any) -> None:
        self.heartbeats[heartbeat["engine_id"]] = heartbeat


class SupabaseOperationalStore:
    """서버 측 역할 JWT로 PostgREST와 RPC를 호출하는 운영 저장소."""

    def __init__(
        self,
        *,
        url: str,
        api_key: str,
        access_token: str | None = None,
        timeout_seconds: float = 10.0,
        notifier: Any | None = None,
    ) -> None:
        if not url or not api_key:
            raise ValueError("Supabase URL and API key are required")
        self.url = url.rstrip("/")
        self.api_key = api_key
        self.access_token = access_token or api_key
        self.timeout_seconds = timeout_seconds
        self.notifier = notifier

        if self.notifier is None:
            try:
                import os
                from pathlib import Path
                from orchestrator.config import load_selective_env
                from orchestrator.kakao import KakaoNotifier, KakaoTokenStore
                from orchestrator.slack import SlackNotifier
                from orchestrator.notifier import NotificationManager

                # 현재 파일 기준 상위 디렉토리(research/)에서 .env 및 .env.paper 로드
                root = Path(__file__).resolve().parents[1]
                load_selective_env(root / ".env")
                load_selective_env(root / ".env.paper")

                kakao_key = os.getenv("KAKAO_REST_API_KEY")
                kakao_notifier = None
                if kakao_key:
                    state_root = root / "orchestrator_state"
                    store = KakaoTokenStore(state_root / "kakao_tokens.json")
                    kakao_notifier = KakaoNotifier(
                        rest_api_key=kakao_key,
                        redirect_uri=os.getenv(
                            "KAKAO_REDIRECT_URI",
                            "http://localhost:8765/oauth/kakao/callback",
                        ),
                        client_secret=os.getenv("KAKAO_CLIENT_SECRET"),
                        token_store=store,
                    )
                slack_token = os.getenv("SLACK_BOT_TOKEN")
                slack_notifier = SlackNotifier(bot_token=slack_token) if slack_token else None
                
                self.notifier = NotificationManager(kakao=kakao_notifier, slack=slack_notifier)
            except Exception:
                # 오류 발생 시 조용히 넘어감 (알림 연동 생략)
                pass

    def get_active_deployment(
        self,
        environment: DeploymentEnvironment,
    ) -> ActiveDeployment:
        deployments = self._request(
            "GET",
            "deployments",
            query={
                "select": (
                    "id,environment,status,strategy_version_id"
                ),
                "environment": f"eq.{environment.value}",
                "status": "eq.active",
                "limit": "1",
            },
        )
        if not deployments:
            raise LookupError(
                f"active deployment not found for {environment.value}"
            )
        deployment = deployments[0]
        strategies = self._request(
            "GET",
            "strategy_versions",
            query={
                "select": (
                    "id,run_id,artifact_path,sha256,schema_version,"
                    "code_version,market_data_mode,research_gate_passed,"
                    "approval_status,approved_by,approved_at"
                ),
                "id": f"eq.{deployment['strategy_version_id']}",
                "limit": "1",
            },
        )
        if not strategies:
            raise LookupError("active deployment strategy version not found")
        strategy = strategies[0]
        return ActiveDeployment(
            deployment_id=deployment["id"],
            environment=deployment["environment"],
            status=deployment["status"],
            strategy_version_id=strategy["id"],
            **{
                key: value
                for key, value in strategy.items()
                if key != "id"
            },
        )

    def register_strategy_version(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request(
            "POST",
            "strategy_versions",
            body=payload,
            prefer="return=representation",
        )[0]

    def get_strategy_version_by_run_id(
        self,
        run_id: str,
    ) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "strategy_versions",
            query={
                "select": (
                    "id,run_id,artifact_path,sha256,schema_version,"
                    "code_version,market_data_mode,research_gate_passed,"
                    "approval_status,approved_by,approved_at"
                ),
                "run_id": f"eq.{run_id}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def approve_strategy_version(
        self,
        *,
        strategy_version_id: str,
        approval_status: ApprovalStatus,
        approved_by: str,
    ) -> dict[str, Any]:
        return self._rpc(
            "approve_strategy_version",
            {
                "p_strategy_version_id": strategy_version_id,
                "p_approval_status": approval_status.value,
                "p_approved_by": approved_by,
            },
        )

    def create_deployment(
        self,
        *,
        environment: DeploymentEnvironment,
        strategy_version_id: str,
        reason: str,
    ) -> dict[str, Any]:
        return self._rpc(
            "create_deployment",
            {
                "p_environment": environment.value,
                "p_strategy_version_id": strategy_version_id,
                "p_reason": reason,
            },
        )

    def activate_deployment(
        self,
        *,
        deployment_id: str,
        activated_by: str,
    ) -> dict[str, Any]:
        return self._rpc(
            "activate_deployment",
            {
                "p_deployment_id": deployment_id,
                "p_activated_by": activated_by,
            },
        )

    def rollback_deployment(
        self,
        *,
        environment: DeploymentEnvironment,
        target_deployment_id: str,
        reason: str,
        activated_by: str,
    ) -> dict[str, Any]:
        return self._rpc(
            "rollback_deployment",
            {
                "p_environment": environment.value,
                "p_target_deployment_id": target_deployment_id,
                "p_reason": reason,
                "p_activated_by": activated_by,
            },
        )

    def reconcile_order(
        self,
        *,
        deployment_id: str,
        broker: str,
        order: BrokerOrder,
    ) -> None:
        self._rpc(
            "reconcile_order_state",
            {
                "p_deployment_id": deployment_id,
                "p_broker": broker,
                "p_broker_order_id": order.order_id,
                "p_idempotency_key": order.request.idempotency_key,
                "p_symbol": order.request.symbol,
                "p_side": order.request.side.value,
                "p_order_type": order.request.order_type,
                "p_quantity": order.request.quantity,
                "p_limit_price": order.request.limit_price,
                "p_status": order.status.value,
                "p_filled_quantity": order.filled_quantity,
                "p_average_fill_price": order.average_fill_price,
                "p_rejection_reason": order.rejection_reason,
                "p_submitted_at": order.submitted_at.isoformat(),
                "p_updated_at": order.updated_at.isoformat(),
            },
        )
        if self.notifier:
            try:
                if order.status == BrokerOrderStatus.REJECTED:
                    title = f"주문 거부 알림 ({order.request.symbol})"
                    msg = (
                        f"배포 ID: {deployment_id}\n"
                        f"브로커: {broker}\n"
                        f"주문 번호: {order.order_id}\n"
                        f"구분: {order.request.side.value}\n"
                        f"수량: {order.request.quantity}\n"
                        f"거부 사유: {order.rejection_reason or '없음'}"
                    )
                    self.notifier.notify_paper(title, msg)
                elif order.status == BrokerOrderStatus.FILLED:
                    title = f"주문 체결 완료 ({order.request.symbol})"
                    msg = (
                        f"배포 ID: {deployment_id}\n"
                        f"브로커: {broker}\n"
                        f"주문 번호: {order.order_id}\n"
                        f"구분: {order.request.side.value}\n"
                        f"체결 수량: {order.filled_quantity}\n"
                        f"체결 평균가: {f'{order.average_fill_price:,.0f}원' if order.average_fill_price else 'N/A'}"
                    )
                    self.notifier.notify_paper(title, msg)
            except Exception:
                pass

    def reconcile_position(
        self,
        *,
        deployment_id: str,
        broker: str,
        symbol: str,
        position: BrokerPosition | None,
        idempotency_key: str,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self._rpc(
            "reconcile_position_state",
            {
                "p_deployment_id": deployment_id,
                "p_broker": broker,
                "p_broker_position_id": f"{broker}:{symbol}",
                "p_idempotency_key": idempotency_key,
                "p_symbol": symbol,
                "p_quantity": 0 if position is None else position.quantity,
                "p_average_price": (
                    None if position is None else position.average_price
                ),
                "p_reconciled_at": now,
            },
        )

    def record_event(self, **event: Any) -> None:
        if event["event_type"] not in {"fsm_transition", "error"}:
            raise ValueError("only FSM transitions and errors may be stored")
        self._request(
            "POST",
            "engine_events",
            body=event,
            prefer="return=minimal",
        )
        if event["event_type"] == "error" and self.notifier:
            title = f"엔진 에러 감지 ({event.get('symbol')})"
            msg = (
                f"배포 ID: {event.get('deployment_id')}\n"
                f"엔진 ID: {event.get('engine_id')}\n"
                f"에러 코드: {event.get('error_code')}\n"
                f"메시지: {event.get('message')}"
            )
            try:
                self.notifier.notify_critical(title, msg)
            except Exception:
                pass

    def heartbeat(self, **heartbeat: Any) -> None:
        payload = {
            **heartbeat,
            "environment": heartbeat["environment"].value,
            "heartbeat_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._request(
            "POST",
            "engine_heartbeats",
            query={"on_conflict": "engine_id"},
            body=payload,
            prefer="resolution=merge-duplicates,return=minimal",
        )

    def _rpc(self, name: str, body: dict[str, Any]) -> Any:
        return self._request("POST", f"rpc/{name}", body=body)

    def _request(
        self,
        method: str,
        resource: str,
        *,
        query: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        prefer: str | None = None,
    ) -> Any:
        endpoint = f"{self.url}/rest/v1/{resource}"
        if query:
            endpoint = f"{endpoint}?{urlencode(query)}"
        headers = {
            "apikey": self.api_key,
            "authorization": f"Bearer {self.access_token}",
            "content-type": "application/json; charset=utf-8",
        }
        if prefer:
            headers["prefer"] = prefer
        request = Request(
            endpoint,
            data=(
                json.dumps(body).encode("utf-8")
                if body is not None
                else None
            ),
            headers=headers,
            method=method,
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                content = response.read()
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"Supabase operational request failed: "
                f"HTTP {exc.code} {detail[:500]}"
            ) from exc
        if not content:
            return None
        return json.loads(content.decode("utf-8"))
