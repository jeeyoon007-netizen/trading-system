"""Supabase Auth에 Dashboard 전용 사용자를 생성한다."""

from __future__ import annotations

import getpass
import json
import urllib.error
import urllib.request
from pathlib import Path


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def main() -> None:
    env = load_env(Path("research/.env"))
    url = env.get("SUPABASE_URL", "").rstrip("/")
    service_role_key = env.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not url or not service_role_key:
        raise SystemExit(
            "research/.env의 SUPABASE_URL과 "
            "SUPABASE_SERVICE_ROLE_KEY가 필요합니다."
        )

    email = input("Dashboard 전용 이메일 입력: ").strip()
    password = getpass.getpass("Dashboard 전용 비밀번호 입력: ")
    password_confirmation = getpass.getpass("비밀번호 확인: ")
    if not email:
        raise SystemExit("이메일이 비어 있습니다.")
    if len(password) < 12:
        raise SystemExit("비밀번호는 12자 이상이어야 합니다.")
    if password != password_confirmation:
        raise SystemExit("비밀번호가 일치하지 않습니다.")

    body = json.dumps(
        {
            "email": email,
            "password": password,
            "email_confirm": True,
            "app_metadata": {"stockpulse_role": "dashboard"},
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        f"{url}/auth/v1/admin/users",
        data=body,
        method="POST",
        headers={
            "apikey": service_role_key,
            "authorization": f"Bearer {service_role_key}",
            "content-type": "application/json; charset=utf-8",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise SystemExit(
            f"Dashboard 사용자 생성 실패: HTTP {exc.code} {detail}"
        ) from exc

    print("\nDashboard 전용 사용자가 생성되었습니다.")
    print(f"사용자 ID: {result.get('id', 'unknown')}")
    print("\nVercel 서버 환경 변수에 다음 항목을 설정하세요.")
    print(f"SUPABASE_DASHBOARD_EMAIL={email}")
    print("SUPABASE_DASHBOARD_PASSWORD=방금 입력한 비밀번호")


if __name__ == "__main__":
    main()
