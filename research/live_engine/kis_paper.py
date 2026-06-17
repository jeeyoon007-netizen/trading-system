"""KIS 국내주식 모의투자 Broker adapter."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from urllib.request import Request, urlopen

from live_engine.models import (
    BrokerOrder,
    BrokerOrderStatus,
    BrokerPosition,
    OrderRequest,
    OrderSide,
)

KST = timezone(timedelta(hours=9))
PAPER_BASE_URL = "https://openapivts.koreainvestment.com:29443"


class KISTransport(Protocol):
    def request(
        self,
        method: str,
        path: str,
        tr_id: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, str] | None = None,
    ) -> dict[str, Any]: ...


class KISHttpTransport:
    """표준 라이브러리만 사용하는 KIS 모의투자 HTTP transport."""

    def __init__(
        self,
        *,
        app_key: str,
        app_secret: str,
        timeout_seconds: float = 10.0,
        base_url: str = PAPER_BASE_URL,
    ) -> None:
        self.app_key = app_key
        self.app_secret = app_secret
        self.timeout_seconds = timeout_seconds
        self.base_url = base_url.rstrip("/")
        self._access_token: str | None = None

    def request(
        self,
        method: str,
        path: str,
        tr_id: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        from urllib.parse import urlencode

        url = f"{self.base_url}{path}"
        if params:
            url = f"{url}?{urlencode(params)}"
        payload = (
            json.dumps(body).encode("utf-8")
            if body is not None
            else None
        )
        headers = {
            "authorization": f"Bearer {self._token()}",
            "appkey": self.app_key,
            "appsecret": self.app_secret,
            "tr_id": tr_id,
            "custtype": "P",
            "content-type": "application/json; charset=utf-8",
        }
        if body is not None:
            headers["hashkey"] = self._hashkey(body)
        import urllib.error
        import time

        for attempt in range(5):
            request = Request(
                url,
                data=payload,
                headers=headers,
                method=method,
            )
            try:
                with urlopen(request, timeout=self.timeout_seconds) as response:
                    result = json.loads(response.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                body_str = ""
                try:
                    body_str = exc.read().decode("utf-8")
                except Exception:
                    pass
                if "EGW00201" in body_str or "EGW00133" in body_str or exc.code == 429 or (exc.code == 500 and "초당" in body_str) or (exc.code == 403 and "초당" in body_str):
                    if attempt < 4:
                        time.sleep(1.5)
                        continue
                raise urllib.error.HTTPError(
                    exc.url, exc.code, f"{exc.msg} (Body: {body_str})", exc.hdrs, None
                )
        if not isinstance(result, dict):
            raise ValueError("KIS response must be a JSON object")
        return result

    def _token(self) -> str:
        if self._access_token is not None:
            return self._access_token
        
        # File-based cache to avoid KIS EGW00133 "초당 발급 제한" rate limit across processes
        import hashlib
        import tempfile
        from pathlib import Path
        
        key_hash = hashlib.sha256(self.app_key.encode("utf-8")).hexdigest()
        cache_path = Path(tempfile.gettempdir()) / f"kis_token_{key_hash}.json"
        
        if cache_path.is_file():
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    cache = json.load(f)
                token = cache.get("access_token")
                expires_at = cache.get("expires_at")
                if token and expires_at and datetime.now(timezone.utc).timestamp() < expires_at:
                    self._access_token = token
                    return token
            except Exception as e:
                print(f"Failed to read token cache: {e}")

        import urllib.error
        import time
        last_exc = None
        for attempt in range(5):
            try:
                payload = self._plain_post(
                    "/oauth2/tokenP",
                    {
                        "grant_type": "client_credentials",
                        "appkey": self.app_key,
                        "appsecret": self.app_secret,
                    },
                )
                token = payload.get("access_token")
                if not isinstance(token, str) or not token:
                    raise ValueError("KIS access token response is invalid")
                
                # Cache token to file
                expires_in = int(payload.get("expires_in", 72000))  # Default to 20 hours
                expires_at = datetime.now(timezone.utc).timestamp() + expires_in - 300  # 5 min buffer
                try:
                    with open(cache_path, "w", encoding="utf-8") as f:
                        json.dump({"access_token": token, "expires_at": expires_at}, f)
                except Exception as e:
                    print(f"Failed to write token cache: {e}")
                
                self._access_token = token
                return token
            except urllib.error.HTTPError as exc:
                last_exc = exc
                body = ""
                try:
                    body = exc.read().decode("utf-8")
                except Exception:
                    pass
                print(f"Token attempt failed: code={exc.code}, body={body}")
                if "EGW00133" in body or exc.code == 429 or (exc.code == 403 and "초당" in body):
                    time.sleep(1.5)
                    continue
                raise urllib.error.HTTPError(
                    exc.url, exc.code, f"{exc.msg} (Body: {body})", exc.hdrs, None
                )
        if last_exc:
            raise RuntimeError(f"KIS token request failed: {last_exc.code} {last_exc.reason}. Body details: {getattr(last_exc, 'msg', '')}")
        raise ValueError("KIS token request failed due to rate limits")

    def _hashkey(self, body: dict[str, str]) -> str:
        payload = self._plain_post(
            "/uapi/hashkey",
            body,
            headers={
                "appkey": self.app_key,
                "appsecret": self.app_secret,
            },
        )
        value = payload.get("HASH")
        if not isinstance(value, str) or not value:
            raise ValueError("KIS hashkey response is invalid")
        return value

    def _plain_post(
        self,
        path: str,
        body: dict[str, str],
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        import urllib.error
        import time

        for attempt in range(5):
            request = Request(
                f"{self.base_url}{path}",
                data=json.dumps(body).encode("utf-8"),
                headers={
                    "content-type": "application/json; charset=utf-8",
                    **(headers or {}),
                },
                method="POST",
            )
            try:
                with urlopen(request, timeout=self.timeout_seconds) as response:
                    result = json.loads(response.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                body_str = ""
                try:
                    body_str = exc.read().decode("utf-8")
                except Exception:
                    pass
                if "EGW00201" in body_str or "EGW00133" in body_str or exc.code == 429 or (exc.code == 500 and "초당" in body_str) or (exc.code == 403 and "초당" in body_str):
                    if attempt < 4:
                        time.sleep(1.5)
                        continue
                raise urllib.error.HTTPError(
                    exc.url, exc.code, f"{exc.msg} (Body: {body_str})", exc.hdrs, None
                )
        if not isinstance(result, dict):
            raise ValueError("KIS response must be a JSON object")
        return result


class KISPaperBroker:
    """실전 URL을 지원하지 않는 KIS 모의투자 전용 adapter."""

    def __init__(
        self,
        *,
        transport: KISTransport,
        account_number: str,
        account_product_code: str,
        enable_order_submission: bool = False,
    ) -> None:
        if not account_number or not account_product_code:
            raise ValueError("KIS paper account information is required")
        self.transport = transport
        self.account_number = account_number
        self.account_product_code = account_product_code
        self.enable_order_submission = enable_order_submission
        self._orders: dict[str, BrokerOrder] = {}
        self._idempotency: dict[str, str] = {}
        self._organization_numbers: dict[str, str] = {}

    def submit_order(self, request: OrderRequest) -> BrokerOrder:
        self._require_enabled()
        existing = self._idempotency.get(request.idempotency_key)
        if existing is not None:
            return self._orders[existing]
        if abs(request.quantity - round(request.quantity)) > 1e-9:
            raise ValueError("KIS domestic stock orders require whole shares")
        body = {
            "CANO": self.account_number,
            "ACNT_PRDT_CD": self.account_product_code,
            "PDNO": request.symbol,
            "ORD_DVSN": "01" if request.order_type == "market" else "00",
            "ORD_QTY": str(int(round(request.quantity))),
            "ORD_UNPR": (
                "0"
                if request.order_type == "market"
                else str(int(round(request.limit_price)))
            ),
            "EXCG_ID_DVSN_CD": "KRX",
            "SLL_TYPE": "01" if request.side == OrderSide.SELL else "",
            "CNDT_PRIC": "",
        }
        tr_id = (
            "VTTC0012U"
            if request.side == OrderSide.BUY
            else "VTTC0011U"
        )
        response = self.transport.request(
            "POST",
            "/uapi/domestic-stock/v1/trading/order-cash",
            tr_id,
            body=body,
        )
        now = datetime.now(timezone.utc)
        if response.get("rt_cd") != "0":
            order_id = f"REJECTED-{len(self._orders) + 1:06d}"
            order = BrokerOrder(
                order_id=order_id,
                request=request,
                status=BrokerOrderStatus.REJECTED,
                rejection_reason=(
                    f"{response.get('msg_cd', '')} "
                    f"{response.get('msg1', '')}"
                ).strip(),
                submitted_at=now,
                updated_at=now,
            )
        else:
            output = response.get("output") or {}
            order_id = str(output.get("ODNO") or output.get("odno") or "")
            if not order_id:
                raise ValueError("KIS order response is missing ODNO")
            organization = str(
                output.get("KRX_FWDG_ORD_ORGNO")
                or output.get("krx_fwdg_ord_orgno")
                or ""
            )
            self._organization_numbers[order_id] = organization
            order = BrokerOrder(
                order_id=order_id,
                request=request,
                status=BrokerOrderStatus.SUBMITTED,
                submitted_at=now,
                updated_at=now,
            )
        self._orders[order.order_id] = order
        self._idempotency[request.idempotency_key] = order.order_id
        return order

    def get_order(self, order_id: str) -> BrokerOrder:
        cached = self._orders[order_id]
        today = datetime.now(KST).strftime("%Y%m%d")
        response = self.transport.request(
            "GET",
            "/uapi/domestic-stock/v1/trading/inquire-daily-ccld",
            "VTTC0081R",
            params={
                "CANO": self.account_number,
                "ACNT_PRDT_CD": self.account_product_code,
                "INQR_STRT_DT": today,
                "INQR_END_DT": today,
                "SLL_BUY_DVSN_CD": "00",
                "PDNO": cached.request.symbol,
                "CCLD_DVSN": "00",
                "INQR_DVSN": "00",
                "INQR_DVSN_3": "00",
                "ORD_GNO_BRNO": "",
                "ODNO": order_id,
                "INQR_DVSN_1": "",
                "CTX_AREA_FK100": "",
                "CTX_AREA_NK100": "",
                "EXCG_ID_DVSN_CD": "KRX",
            },
        )
        rows = response.get("output1") or []
        row = next(
            (
                item
                for item in rows
                if str(item.get("odno") or item.get("ODNO") or "")
                == order_id
            ),
            None,
        )
        if row is None:
            return cached
        quantity = _number(row, "ord_qty", "ORD_QTY")
        filled = _number(row, "tot_ccld_qty", "TOT_CCLD_QTY")
        remaining = _number(row, "rmn_qty", "RMN_QTY")
        average = _number(
            row,
            "avg_prvs",
            "AVG_PRVS",
            "avg_ccld_prc",
            "AVG_CCLD_PRC",
        )
        name = str(
            row.get("ord_dvsn_name")
            or row.get("ORD_DVSN_NAME")
            or ""
        )
        if quantity > 0 and filled >= quantity:
            status = BrokerOrderStatus.FILLED
        elif filled > 0:
            status = BrokerOrderStatus.PARTIALLY_FILLED
        elif remaining == 0 or "취소" in name:
            status = BrokerOrderStatus.CANCELLED
        else:
            status = BrokerOrderStatus.SUBMITTED
        updated = cached.model_copy(
            update={
                "status": status,
                "filled_quantity": filled,
                "average_fill_price": average if average > 0 else None,
                "updated_at": datetime.now(timezone.utc),
            }
        )
        self._orders[order_id] = updated
        return updated

    def cancel_order(self, order_id: str) -> BrokerOrder:
        self._require_enabled()
        order = self._orders[order_id]
        organization = self._organization_numbers.get(order_id, "")
        response = self.transport.request(
            "POST",
            "/uapi/domestic-stock/v1/trading/order-rvsecncl",
            "VTTC0013U",
            body={
                "CANO": self.account_number,
                "ACNT_PRDT_CD": self.account_product_code,
                "KRX_FWDG_ORD_ORGNO": organization,
                "ORGN_ODNO": order_id,
                "ORD_DVSN": "00",
                "RVSE_CNCL_DVSN_CD": "02",
                "ORD_QTY": "0",
                "ORD_UNPR": "0",
                "QTY_ALL_ORD_YN": "Y",
                "EXCG_ID_DVSN_CD": "KRX",
            },
        )
        if response.get("rt_cd") != "0":
            raise RuntimeError(
                f"KIS cancel failed: {response.get('msg_cd')} "
                f"{response.get('msg1')}"
            )
        updated = order.model_copy(
            update={
                "status": BrokerOrderStatus.CANCELLED,
                "updated_at": datetime.now(timezone.utc),
            }
        )
        self._orders[order_id] = updated
        return updated

    def list_open_orders(self) -> list[BrokerOrder]:
        orders = [self.get_order(order_id) for order_id in self._orders]
        return [
            order
            for order in orders
            if order.status
            in {
                BrokerOrderStatus.SUBMITTED,
                BrokerOrderStatus.PARTIALLY_FILLED,
            }
        ]

    def get_position(self, symbol: str) -> BrokerPosition | None:
        response = self.transport.request(
            "GET",
            "/uapi/domestic-stock/v1/trading/inquire-balance",
            "VTTC8434R",
            params={
                "CANO": self.account_number,
                "ACNT_PRDT_CD": self.account_product_code,
                "AFHR_FLPR_YN": "N",
                "OFL_YN": "",
                "INQR_DVSN": "02",
                "UNPR_DVSN": "01",
                "FUND_STTL_ICLD_YN": "N",
                "FNCG_AMT_AUTO_RDPT_YN": "N",
                "PRCS_DVSN": "00",
                "CTX_AREA_FK100": "",
                "CTX_AREA_NK100": "",
            },
        )
        for row in response.get("output1") or []:
            if str(row.get("pdno") or row.get("PDNO") or "") != symbol:
                continue
            quantity = _number(row, "hldg_qty", "HLDG_QTY")
            average = _number(row, "pchs_avg_pric", "PCHS_AVG_PRIC")
            if quantity > 0 and average > 0:
                return BrokerPosition(
                    symbol=symbol,
                    quantity=quantity,
                    average_price=average,
                )
        return None

    def _require_enabled(self) -> None:
        if not self.enable_order_submission:
            raise RuntimeError(
                "KIS paper order submission is disabled by default"
            )


def _number(row: dict[str, Any], *keys: str) -> float:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return float(value)
    return 0.0
