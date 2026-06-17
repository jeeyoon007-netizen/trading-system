"""KIS 모의투자 수급과 KRX 확정치 조회."""

from __future__ import annotations

import json
import io
import random
import time
import urllib.parse
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SupplyFlow:
    stock_code: str
    foreign_net_buy: float
    institution_net_buy: float
    personal_net_buy: float = 0.0
    securities_net_buy: float = 0.0
    investment_trust_net_buy: float = 0.0
    private_fund_net_buy: float = 0.0
    bank_net_buy: float = 0.0
    insurance_net_buy: float = 0.0
    merchant_bank_net_buy: float = 0.0
    pension_fund_net_buy: float = 0.0
    other_corporation_net_buy: float = 0.0
    other_organization_net_buy: float = 0.0
    foreign_net_buy_quantity: float = 0.0
    institution_net_buy_quantity: float = 0.0
    personal_net_buy_quantity: float = 0.0


class KisPaperSupplyClient:
    def __init__(
        self,
        *,
        app_key: str,
        app_secret: str,
        request: Any = urllib.request.urlopen,
        sleep: Any = time.sleep,
    ) -> None:
        self.app_key = app_key
        self.app_secret = app_secret
        self.request = request
        self.sleep = sleep
        self.base_url = "https://openapivts.koreainvestment.com:29443"
        self._token: str | None = None
        self._last_request_at = 0.0

    def fetch(
        self,
        stock_codes: list[str],
        business_date: str,
    ) -> dict[str, SupplyFlow]:
        result: dict[str, SupplyFlow] = {}
        for code in stock_codes:
            params = urllib.parse.urlencode(
                {
                    "FID_COND_MRKT_DIV_CODE": "J",
                    "FID_INPUT_ISCD": code,
                    "FID_INPUT_DATE_1": business_date.replace("-", ""),
                    "FID_ORG_ADJ_PRC": "",
                    "FID_ETC_CLS_CODE": "",
                }
            )
            payload = self._get_json(
                "/uapi/domestic-stock/v1/quotations/"
                f"investor-trade-by-stock-daily?{params}",
                tr_id="FHPTJ04160001",
            )
            row = _daily_investor_row(payload, business_date)
            if row is None:
                continue
            result[code] = SupplyFlow(
                stock_code=code,
                foreign_net_buy=_first_number(
                    row,
                    "frgn_ntby_tr_pbmn",
                ),
                institution_net_buy=_first_number(
                    row,
                    "orgn_ntby_tr_pbmn",
                ),
                personal_net_buy=_first_number(
                    row,
                    "prsn_ntby_tr_pbmn",
                ),
                securities_net_buy=_first_number(
                    row,
                    "scrt_ntby_tr_pbmn",
                ),
                investment_trust_net_buy=_first_number(
                    row,
                    "ivtr_ntby_tr_pbmn",
                ),
                private_fund_net_buy=_first_number(
                    row,
                    "pe_fund_ntby_tr_pbmn",
                ),
                bank_net_buy=_first_number(
                    row,
                    "bank_ntby_tr_pbmn",
                ),
                insurance_net_buy=_first_number(
                    row,
                    "insu_ntby_tr_pbmn",
                ),
                merchant_bank_net_buy=_first_number(
                    row,
                    "mrbn_ntby_tr_pbmn",
                ),
                pension_fund_net_buy=_first_number(
                    row,
                    "fund_ntby_tr_pbmn",
                ),
                other_corporation_net_buy=_first_number(
                    row,
                    "etc_corp_ntby_tr_pbmn",
                ),
                other_organization_net_buy=_first_number(
                    row,
                    "etc_orgt_ntby_tr_pbmn",
                ),
                foreign_net_buy_quantity=_first_number(
                    row,
                    "frgn_ntby_qty",
                ),
                institution_net_buy_quantity=_first_number(
                    row,
                    "orgn_ntby_qty",
                ),
                personal_net_buy_quantity=_first_number(
                    row,
                    "prsn_ntby_qty",
                ),
            )
        return result

    def _get_json(self, path: str, *, tr_id: str) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(5):
            try:
                self._throttle()
                request = urllib.request.Request(
                    f"{self.base_url}{path}",
                    headers={
                        "authorization": f"Bearer {self._access_token()}",
                        "appkey": self.app_key,
                        "appsecret": self.app_secret,
                        "tr_id": tr_id,
                        "custtype": "P",
                    },
                )
                with self.request(request, timeout=10) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                if payload.get("rt_cd") != "0":
                    raise RuntimeError(
                        f"KIS 수급 조회 실패: {payload.get('msg_cd')} "
                        f"{payload.get('msg1')}"
                    )
                return payload
            except Exception as exc:
                last_error = exc
                if attempt == 4:
                    break
                self.sleep(min(0.4 * (2**attempt) + random.random() * 0.5, 10))
        raise RuntimeError("KIS 수급 조회 재시도 소진") from last_error

    def _access_token(self) -> str:
        if self._token:
            return self._token
        request = urllib.request.Request(
            f"{self.base_url}/oauth2/tokenP",
            data=json.dumps(
                {
                    "grant_type": "client_credentials",
                    "appkey": self.app_key,
                    "appsecret": self.app_secret,
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.request(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self._token = str(payload["access_token"])
        return self._token

    def _throttle(self) -> None:
        wait = self._last_request_at + 0.4 - time.monotonic()
        if wait > 0:
            self.sleep(wait)
        self._last_request_at = time.monotonic()


class PyKrxSupplyClient:
    """pykrx의 종목별 일자 수급을 KRX 확정치 계약으로 정규화한다."""

    def __init__(
        self,
        *,
        krx_id: str,
        krx_password: str,
        stock_module: Any | None = None,
        sleep: Any = time.sleep,
    ) -> None:
        if not krx_id or not krx_password:
            raise ValueError("KRX_ID와 KRX_PW가 필요합니다.")
        # pykrx 로그인 구현이 직접 읽을 수 있도록 프로세스 환경에 유지합니다.
        import os

        os.environ["KRX_ID"] = krx_id
        os.environ["KRX_PW"] = krx_password
        if stock_module is None:
            try:
                with redirect_stdout(io.StringIO()), redirect_stderr(
                    io.StringIO()
                ):
                    from pykrx import stock as stock_module
            except ImportError as exc:
                raise RuntimeError(
                    "KRX 검증에는 pykrx 설치가 필요합니다: pip install -e ."
                ) from exc
        self.stock = stock_module
        self.sleep = sleep

    def fetch(
        self,
        business_date: str,
        stock_codes: list[str],
    ) -> dict[str, SupplyFlow]:
        query_date = business_date.replace("-", "")
        result: dict[str, SupplyFlow] = {}
        for index, code in enumerate(stock_codes):
            if index:
                self.sleep(0.5)
            with redirect_stdout(io.StringIO()), redirect_stderr(
                io.StringIO()
            ):
                frame = self.stock.get_market_trading_value_by_date(
                    query_date,
                    query_date,
                    code,
                )
            if frame is None or frame.empty:
                continue
            row = frame.iloc[-1]
            result[code] = SupplyFlow(
                stock_code=code,
                foreign_net_buy=_series_number(
                    row,
                    "외국인합계",
                    "외국인",
                ),
                institution_net_buy=_series_number(
                    row,
                    "기관합계",
                    "기관",
                ),
                personal_net_buy=_series_number(row, "개인"),
                other_corporation_net_buy=_series_number(
                    row,
                    "기타법인",
                ),
            )
        return result

def _first_text(payload: dict[str, Any], *names: str) -> str:
    for name in names:
        value = payload.get(name)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _first_number(payload: dict[str, Any], *names: str) -> float:
    value = _first_text(payload, *names).replace(",", "")
    try:
        return float(value)
    except ValueError:
        return 0.0


def _optional_number(
    payload: dict[str, Any],
    *names: str,
) -> float | None:
    value = _first_text(payload, *names)
    if not value:
        return None
    try:
        return float(value.replace(",", ""))
    except ValueError:
        return None


def _daily_investor_row(
    payload: dict[str, Any],
    business_date: str,
) -> dict[str, Any] | None:
    expected = business_date.replace("-", "")
    rows: list[dict[str, Any]] = []
    for output_name in ("output1", "output2", "output"):
        output = payload.get(output_name)
        if isinstance(output, dict):
            rows.append(output)
        elif isinstance(output, list):
            rows.extend(row for row in output if isinstance(row, dict))
    for row in rows:
        if _first_text(row, "stck_bsop_date", "date") == expected:
            return row
    return rows[0] if rows else None


def _series_number(row: Any, *names: str) -> float:
    for name in names:
        try:
            value = row[name]
        except (KeyError, TypeError):
            continue
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                continue
    return 0.0


# 기존 import 사용자를 위한 호환 별칭입니다.
KrxOpenApiClient = PyKrxSupplyClient
