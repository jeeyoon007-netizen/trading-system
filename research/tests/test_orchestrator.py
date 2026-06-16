from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import polars as pl
import pytest

from orchestrator.champion import ChampionManager
from orchestrator.config import (
    OrchestratorSettings,
    _validate_supabase_role_jwt,
)
from orchestrator.features import build_feature_dataset
from orchestrator.guardrails import (
    assert_paper_only_environment,
    assert_research_payload,
)
from orchestrator.kakao import KakaoNotifier, KakaoTokenStore
from orchestrator.market_data import (
    KisPaperSupplyClient,
    KrxOpenApiClient,
    SupplyFlow,
)
from orchestrator.metadata import AutomationMetadataStore
from orchestrator.r2 import R2Archive


@pytest.fixture
def orchestrator_tmp():
    path = Path("tests") / "_orchestrator_tmp" / str(uuid4())
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_paper_guard_blocks_real_credentials(monkeypatch):
    monkeypatch.setenv("KIS_APP_KEY", "real")
    with pytest.raises(RuntimeError, match="실전 KIS"):
        assert_paper_only_environment()


def test_research_payload_blocks_order_keywords():
    with pytest.raises(PermissionError, match="주문 계열"):
        assert_research_payload({"action": "cancel_order"})


def test_feature_dataset_passes_exact_krx_cross_check(orchestrator_tmp):
    business_date = date(2026, 6, 12)
    raw_root = orchestrator_tmp / "raw"
    canonical_root = orchestrator_tmp / "canonical"
    raw_path = raw_root / "005930" / "1m" / "2026-06-12.parquet"
    canonical_path = canonical_root / "005930" / "15m.parquet"
    raw_path.parent.mkdir(parents=True)
    canonical_path.parent.mkdir(parents=True)
    raw_times = [
        datetime(2026, 6, 12, 9) + timedelta(minutes=index)
        for index in range(10)
    ]
    pl.DataFrame(
        {
            "timestamp": raw_times,
            "open": [110.0] * 10,
            "high": [111.0] * 10,
            "low": [109.0] * 10,
            "close": [110.0] * 10,
            "volume": [200] * 5 + [100] * 5,
        }
    ).write_parquet(raw_path)
    pl.DataFrame(
        {
            "timestamp": [
                datetime(2026, 6, 11, 15, 15),
                datetime(2026, 6, 12, 9),
            ],
            "open": [100.0, 110.0],
            "high": [101.0, 111.0],
            "low": [99.0, 109.0],
            "close": [100.0, 110.0],
            "volume": [1000, 1000],
        }
    ).write_parquet(canonical_path)
    supply = {
        "005930": SupplyFlow(
            "005930",
            1000.0,
            -500.0,
            personal_net_buy=-500.0,
            pension_fund_net_buy=200.0,
        )
    }

    feature, manifest_path, manifest = build_feature_dataset(
        business_date=business_date,
        raw_root=raw_root,
        canonical_root=canonical_root,
        output_root=orchestrator_tmp / "features",
        stock_codes=["005930"],
        kis_supply=supply,
        krx_supply=supply,
    )

    frame = pl.read_parquet(feature)
    assert frame.item(0, "Gap_Pct") == pytest.approx(10.0)
    assert frame.item(0, "vol_surge_ratio") > 1.0
    assert frame.item(0, "net_buy_personal") == -500.0
    assert frame.item(0, "net_buy_pension_fund") == 200.0
    assert manifest["qa_pass"] is True
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["qa_pass"]


def test_feature_dataset_fails_when_selected_input_is_missing(orchestrator_tmp):
    _, _, manifest = build_feature_dataset(
        business_date=date(2026, 6, 12),
        raw_root=orchestrator_tmp / "raw",
        canonical_root=orchestrator_tmp / "canonical",
        output_root=orchestrator_tmp / "features",
        stock_codes=["005930"],
        kis_supply={},
        krx_supply={},
    )

    assert manifest["qa_pass"] is False
    assert manifest["input_coverage_rate"] == 0.0
    assert manifest["missing_input_symbols"] == ["005930"]


def test_r2_upload_verifies_sha256_metadata(orchestrator_tmp):
    source = orchestrator_tmp / "artifact.json"
    source.write_text('{"ok":true}', encoding="utf-8")

    class FakeClient:
        metadata = {}

        def put_object(self, **kwargs):
            self.metadata = kwargs["Metadata"]

        def head_object(self, **_kwargs):
            return {"Metadata": self.metadata}

    archive = R2Archive(
        account_id="account",
        access_key_id="key",
        secret_access_key="secret",
        bucket="bucket",
        client=FakeClient(),
    )
    result = archive.upload_file(
        source,
        "artifacts/test.json",
        content_type="application/json",
    )

    assert result["key"] == "paper/artifacts/test.json"
    assert result["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()


def test_kakao_authorization_url_uses_registered_redirect(orchestrator_tmp):
    notifier = KakaoNotifier(
        rest_api_key="rest-key",
        redirect_uri="http://localhost:8765/oauth/kakao/callback",
        token_store=KakaoTokenStore(orchestrator_tmp / "tokens.json"),
    )

    url, state = notifier.authorization_url("fixed-state")

    assert "redirect_uri=http%3A%2F%2Flocalhost%3A8765" in url
    assert "scope=talk_message" in url
    assert state == "fixed-state"


def test_kakao_auth_settings_do_not_require_r2_or_kis(
    orchestrator_tmp,
    monkeypatch,
):
    for name in (
        "KIS_MOCK_APP_KEY",
        "KIS_MOCK_APP_SECRET",
        "KIS_PAPER_APP_KEY",
        "KIS_PAPER_APP_SECRET",
        "KRX_ID",
        "KRX_PW",
        "CLOUDFLARE_R2_ACCOUNT_ID",
        "CLOUDFLARE_R2_ACCESS_KEY_ID",
        "CLOUDFLARE_R2_SECRET_ACCESS_KEY",
        "CLOUDFLARE_R2_BUCKET",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KAKAO_REST_API_KEY", "rest-key")

    settings = OrchestratorSettings.from_env(
        orchestrator_tmp,
        require_runtime=False,
    )

    assert settings.kakao_rest_api_key == "rest-key"
    assert settings.r2_bucket == ""


def test_supabase_metadata_uses_api_key_and_role_token_separately():
    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return b"[]"

    def request(req, **_kwargs):
        captured["apikey"] = req.get_header("Apikey")
        captured["authorization"] = req.get_header("Authorization")
        return Response()

    store = AutomationMetadataStore(
        url="https://example.supabase.co",
        api_key="anon-key",
        access_token="research-token",
        request=request,
    )

    store._request("GET", "research_automation_runs")

    assert captured == {
        "apikey": "anon-key",
        "authorization": "Bearer research-token",
    }


def test_supabase_metadata_records_alert_failure_event():
    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return b"[]"

    def request(req, **_kwargs):
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return Response()

    store = AutomationMetadataStore(
        url="https://example.supabase.co",
        api_key="anon-key",
        access_token="research-token",
        request=request,
    )

    store.record_event(
        run_id="00000000-0000-0000-0000-000000000001",
        event_type="alert_failure",
        severity="warning",
        message="Kakao access token이 없습니다.",
        details={"alert_title": "오케스트레이터 실패"},
    )

    assert captured["url"].endswith("/rest/v1/research_automation_events")
    assert captured["body"] == {
        "automation_run_id": "00000000-0000-0000-0000-000000000001",
        "event_type": "alert_failure",
        "severity": "warning",
        "message": "Kakao access token이 없습니다.",
        "details": {"alert_title": "오케스트레이터 실패"},
    }


def test_supabase_role_jwt_requires_authenticated_database_role():
    token = _unsigned_jwt(
        {
            "role": "research_role",
            "stockpulse_role": "research",
        }
    )

    with pytest.raises(ValueError, match="role=authenticated"):
        _validate_supabase_role_jwt(
            token,
            expected_role="research",
            variable_name="SUPABASE_RESEARCH_ROLE_JWT",
        )


def test_supabase_role_jwt_accepts_stockpulse_role():
    token = _unsigned_jwt(
        {
            "role": "authenticated",
            "stockpulse_role": "research",
        }
    )

    _validate_supabase_role_jwt(
        token,
        expected_role="research",
        variable_name="SUPABASE_RESEARCH_ROLE_JWT",
    )


def test_pykrx_client_maps_stock_investor_values(monkeypatch):
    calls = []

    class Row(dict):
        pass

    class Iloc:
        def __getitem__(self, _index):
            return Row(
                {
                    "기관합계": -500,
                    "기타법인": 20,
                    "개인": -520,
                    "외국인합계": 1000,
                    "전체": 0,
                }
            )

    class Frame:
        empty = False
        iloc = Iloc()

    class Stock:
        @staticmethod
        def get_market_trading_value_by_date(start, end, ticker):
            calls.append((start, end, ticker))
            return Frame()

    client = KrxOpenApiClient(
        krx_id="user",
        krx_password="password",
        stock_module=Stock,
        sleep=lambda _seconds: None,
    )

    result = client.fetch("2026-06-12", ["005930"])

    assert calls == [("20260612", "20260612", "005930")]
    assert result["005930"] == SupplyFlow(
        "005930",
        1000.0,
        -500.0,
        personal_net_buy=-520.0,
        other_corporation_net_buy=20.0,
    )
    assert os.environ["KRX_ID"] == "user"
    assert os.environ["KRX_PW"] == "password"


def _unsigned_jwt(claims):
    def encode(value):
        payload = json.dumps(value, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(payload).decode().rstrip("=")

    return f"{encode({'alg': 'HS256', 'typ': 'JWT'})}.{encode(claims)}.signature"


def test_kis_client_fetches_each_selected_stock_by_date():
    requested_urls = []

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return json.dumps(self.payload).encode()

    def request(req, **_kwargs):
        requested_urls.append(req.full_url)
        if req.full_url.endswith("/oauth2/tokenP"):
            return Response({"access_token": "token"})
        return Response(
            {
                "rt_cd": "0",
                "output2": [
                    {
                        "stck_bsop_date": "20260612",
                        "frgn_ntby_tr_pbmn": "1,000",
                        "orgn_ntby_tr_pbmn": "-500",
                        "prsn_ntby_tr_pbmn": "-500",
                        "scrt_ntby_tr_pbmn": "-100",
                        "ivtr_ntby_tr_pbmn": "-200",
                        "pe_fund_ntby_tr_pbmn": "-50",
                        "bank_ntby_tr_pbmn": "10",
                        "insu_ntby_tr_pbmn": "20",
                        "mrbn_ntby_tr_pbmn": "5",
                        "fund_ntby_tr_pbmn": "200",
                        "etc_corp_ntby_tr_pbmn": "15",
                        "etc_orgt_ntby_tr_pbmn": "0",
                        "frgn_ntby_qty": "100",
                        "orgn_ntby_qty": "-50",
                        "prsn_ntby_qty": "-50",
                    }
                ],
            }
        )

    client = KisPaperSupplyClient(
        app_key="key",
        app_secret="secret",
        request=request,
        sleep=lambda _seconds: None,
    )

    result = client.fetch(["005930"], "2026-06-12")

    flow = result["005930"]
    assert flow.foreign_net_buy == 1000.0
    assert flow.institution_net_buy == -500.0
    assert flow.personal_net_buy == -500.0
    assert flow.securities_net_buy == -100.0
    assert flow.investment_trust_net_buy == -200.0
    assert flow.private_fund_net_buy == -50.0
    assert flow.bank_net_buy == 10.0
    assert flow.insurance_net_buy == 20.0
    assert flow.merchant_bank_net_buy == 5.0
    assert flow.pension_fund_net_buy == 200.0
    assert flow.other_corporation_net_buy == 15.0
    assert flow.foreign_net_buy_quantity == 100.0
    assert flow.institution_net_buy_quantity == -50.0
    assert flow.personal_net_buy_quantity == -50.0
    assert any(
        "investor-trade-by-stock-daily" in url
        and "FID_INPUT_ISCD=005930" in url
        and "FID_INPUT_DATE_1=20260612" in url
        for url in requested_urls
    )


def test_champion_pointer_promotes_only_research_gate_pass(orchestrator_tmp):
    run_dir = orchestrator_tmp / "outputs" / "runs" / "run-1"
    run_dir.mkdir(parents=True)
    strategy = {
        "run_id": "run-1",
        "schema_version": "3.0.0",
        "code_version": "test",
        "market_data_mode": "simulation",
    }
    validation = {
        "research_gate_passed": True,
        "performance": {
            "sharpe": 1.2,
            "mdd": 0.1,
            "profit_factor": 1.5,
        },
        "robustness": {"score": 80},
    }
    (run_dir / "strategy.json").write_text(
        json.dumps(strategy),
        encoding="utf-8",
    )
    (run_dir / "manifest.json").write_text(
        json.dumps({"validation": validation}),
        encoding="utf-8",
    )

    result = ChampionManager(research_root=orchestrator_tmp).consider(run_dir)

    assert result["promoted"] is True
    pointer = json.loads(
        (orchestrator_tmp / "outputs" / "research_champion.json").read_text(
            encoding="utf-8"
        )
    )
    assert pointer["run_id"] == "run-1"
