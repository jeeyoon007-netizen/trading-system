"""오케스트레이터 환경 설정."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ALLOWED_ENV_NAMES = {
    "KIS_MOCK_APP_KEY",
    "KIS_MOCK_APP_SECRET",
    "KIS_MOCK_ACCOUNT",
    "KIS_MOCK_ACCOUNT_PRODUCT_CODE",
    "KIS_PAPER_APP_KEY",
    "KIS_PAPER_APP_SECRET",
    "KIS_PAPER_ACCOUNT",
    "KIS_PAPER_ACCOUNT_PRODUCT_CODE",
    "KRX_ID",
    "KRX_PW",
    "SUPABASE_URL",
    "SUPABASE_ANON_KEY",
    "SUPABASE_PUBLISHABLE_KEY",
    "SUPABASE_RESEARCH_ROLE_JWT",
    "SUPABASE_APPROVAL_ROLE_JWT",
    "CLOUDFLARE_R2_ACCOUNT_ID",
    "CLOUDFLARE_R2_ACCESS_KEY_ID",
    "CLOUDFLARE_R2_SECRET_ACCESS_KEY",
    "CLOUDFLARE_R2_BUCKET",
    "CLOUDFLARE_R2_PREFIX",
    "KAKAO_REST_API_KEY",
    "KAKAO_CLIENT_SECRET",
    "KAKAO_REDIRECT_URI",
    "KAKAO_ACCESS_TOKEN",
    "KAKAO_REFRESH_TOKEN",
    "STOCKPULSE_ORCHESTRATOR_ROOT",
    "SLACK_BOT_TOKEN",
}


def load_selective_env(path: Path) -> None:
    """혼합 env 파일에서 연구·모의투자 허용 키만 로드한다."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if name not in ALLOWED_ENV_NAMES or name in os.environ:
            continue
        os.environ[name] = value.strip().strip("'\"")


@dataclass(frozen=True)
class OrchestratorSettings:
    research_root: Path
    data_root: Path
    output_root: Path
    state_root: Path
    kis_mock_app_key: str
    kis_mock_app_secret: str
    krx_id: str
    krx_password: str
    supabase_url: str | None
    supabase_api_key: str | None
    supabase_research_jwt: str | None
    supabase_approval_jwt: str | None
    r2_account_id: str
    r2_access_key_id: str
    r2_secret_access_key: str
    r2_bucket: str
    r2_prefix: str
    kakao_rest_api_key: str
    kakao_client_secret: str | None
    kakao_redirect_uri: str
    slack_bot_token: str | None

    @classmethod
    def from_env(
        cls,
        research_root: Path | None = None,
        *,
        require_runtime: bool = True,
    ) -> "OrchestratorSettings":
        root = (
            research_root.resolve()
            if research_root is not None
            else Path(__file__).resolve().parents[1]
        )
        load_selective_env(root / ".env")
        load_selective_env(root / ".env.paper")
        values = {
            "KIS_PAPER_APP_KEY": _env_first(
                "KIS_PAPER_APP_KEY",
                "KIS_MOCK_APP_KEY",
            ),
            "KIS_PAPER_APP_SECRET": _env_first(
                "KIS_PAPER_APP_SECRET",
                "KIS_MOCK_APP_SECRET",
            ),
            "KRX_ID": os.getenv("KRX_ID"),
            "KRX_PW": os.getenv("KRX_PW"),
            "CLOUDFLARE_R2_ACCOUNT_ID": os.getenv(
                "CLOUDFLARE_R2_ACCOUNT_ID"
            ),
            "CLOUDFLARE_R2_ACCESS_KEY_ID": os.getenv(
                "CLOUDFLARE_R2_ACCESS_KEY_ID"
            ),
            "CLOUDFLARE_R2_SECRET_ACCESS_KEY": os.getenv(
                "CLOUDFLARE_R2_SECRET_ACCESS_KEY"
            ),
            "CLOUDFLARE_R2_BUCKET": os.getenv("CLOUDFLARE_R2_BUCKET"),
            "KAKAO_REST_API_KEY": os.getenv("KAKAO_REST_API_KEY"),
        }
        required_names = (
            tuple(values)
            if require_runtime
            else ("KAKAO_REST_API_KEY",)
        )
        missing = [name for name in required_names if not values[name]]
        if missing:
            raise ValueError(
                "오케스트레이터 필수 환경 변수가 없습니다: "
                + ", ".join(missing)
            )
        supabase_url = os.getenv("SUPABASE_URL")
        supabase_api_key = _env_first(
            "SUPABASE_PUBLISHABLE_KEY",
            "SUPABASE_ANON_KEY",
        )
        supabase_research_jwt = os.getenv("SUPABASE_RESEARCH_ROLE_JWT")
        supabase_approval_jwt = os.getenv("SUPABASE_APPROVAL_ROLE_JWT")
        if supabase_url and (supabase_research_jwt or supabase_approval_jwt):
            if not supabase_api_key:
                raise ValueError(
                    "Supabase 역할 JWT를 사용하려면 "
                    "SUPABASE_ANON_KEY 또는 SUPABASE_PUBLISHABLE_KEY가 필요합니다."
                )
            if supabase_research_jwt:
                _validate_supabase_role_jwt(
                    supabase_research_jwt,
                    expected_role="research",
                    variable_name="SUPABASE_RESEARCH_ROLE_JWT",
                )
            if supabase_approval_jwt:
                _validate_supabase_role_jwt(
                    supabase_approval_jwt,
                    expected_role="approval",
                    variable_name="SUPABASE_APPROVAL_ROLE_JWT",
                )

        state_root = root / "orchestrator_state"
        return cls(
            research_root=root,
            data_root=root / "data",
            output_root=root / "outputs",
            state_root=state_root,
            kis_mock_app_key=str(values["KIS_PAPER_APP_KEY"] or ""),
            kis_mock_app_secret=str(values["KIS_PAPER_APP_SECRET"] or ""),
            krx_id=str(values["KRX_ID"] or ""),
            krx_password=str(values["KRX_PW"] or ""),
            supabase_url=supabase_url,
            supabase_api_key=supabase_api_key,
            supabase_research_jwt=supabase_research_jwt,
            supabase_approval_jwt=supabase_approval_jwt,
            r2_account_id=str(values["CLOUDFLARE_R2_ACCOUNT_ID"] or ""),
            r2_access_key_id=str(values["CLOUDFLARE_R2_ACCESS_KEY_ID"] or ""),
            r2_secret_access_key=str(
                values["CLOUDFLARE_R2_SECRET_ACCESS_KEY"] or ""
            ),
            r2_bucket=str(values["CLOUDFLARE_R2_BUCKET"] or ""),
            r2_prefix=os.getenv("CLOUDFLARE_R2_PREFIX", "paper").strip("/"),
            kakao_rest_api_key=str(values["KAKAO_REST_API_KEY"] or ""),
            kakao_client_secret=os.getenv("KAKAO_CLIENT_SECRET"),
            kakao_redirect_uri=os.getenv(
                "KAKAO_REDIRECT_URI",
                "http://localhost:8765/oauth/kakao/callback",
            ),
            slack_bot_token=os.getenv("SLACK_BOT_TOKEN"),
        )


def _env_first(*names: str) -> str | None:
    for name in names:
        value = os.getenv(name)
        if value:
            return value
    return None


def _validate_supabase_role_jwt(
    token: str,
    *,
    expected_role: str,
    variable_name: str,
) -> None:
    claims = _decode_jwt_claims(token, variable_name)
    database_role = claims.get("role")
    app_metadata = claims.get("app_metadata")
    stockpulse_role = claims.get("stockpulse_role")
    if not stockpulse_role and isinstance(app_metadata, dict):
        stockpulse_role = app_metadata.get("stockpulse_role")
    if database_role != "authenticated" or stockpulse_role != expected_role:
        raise ValueError(
            f"{variable_name} claims가 올바르지 않습니다: "
            f"role=authenticated, stockpulse_role={expected_role}가 필요합니다."
        )
    expires_at = claims.get("exp")
    if isinstance(expires_at, (int, float)):
        now = datetime.now(timezone.utc).timestamp()
        if expires_at <= now:
            raise ValueError(f"{variable_name}가 만료되었습니다.")


def _decode_jwt_claims(token: str, variable_name: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError(f"{variable_name}가 JWT 형식이 아닙니다.")
    try:
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except (ValueError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"{variable_name} JWT payload를 해석할 수 없습니다."
        ) from exc
    if not isinstance(claims, dict):
        raise ValueError(f"{variable_name} JWT payload가 객체가 아닙니다.")
    return claims
