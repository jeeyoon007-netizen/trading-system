"""오케스트레이터 CLI와 Kakao OAuth 로컬 콜백."""

from __future__ import annotations

import argparse
import json
import time
import webbrowser
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from orchestrator.config import OrchestratorSettings
from orchestrator.daily_validator import generate_manifest
from orchestrator.kakao import KakaoNotifier, KakaoTokenStore
from orchestrator.service import ResearchAutomationOrchestrator


SEOUL = ZoneInfo("Asia/Seoul")


def main() -> None:
    parser = argparse.ArgumentParser(description="StockPulse 연구 자동화")
    subparsers = parser.add_subparsers(dest="command", required=True)
    daily = subparsers.add_parser("daily")
    daily.add_argument("--date", default=date.today().isoformat())
    subparsers.add_parser("daemon")
    subparsers.add_parser("kakao-auth")
    alert = subparsers.add_parser("alert")
    alert.add_argument("--title", required=True)
    alert.add_argument("--message", required=True)
    subparsers.add_parser("daily-validate")
    args = parser.parse_args()
    settings = OrchestratorSettings.from_env(
        require_runtime=args.command not in ("kakao-auth", "alert", "daily-validate"),
    )
    if args.command == "kakao-auth":
        _kakao_auth(settings)
        return
    if args.command == "alert":
        store = KakaoTokenStore(settings.state_root / "kakao_tokens.json")
        notifier = KakaoNotifier(
            rest_api_key=settings.kakao_rest_api_key,
            redirect_uri=settings.kakao_redirect_uri,
            client_secret=settings.kakao_client_secret,
            token_store=store,
        )
        notifier.send_admin_alert(args.title, args.message)
        print("Kakao 알림이 성공적으로 전송되었습니다.")
        return
    if args.command == "daily-validate":
        result = generate_manifest(settings)
        print(f"- 총 {result['total']}개 종목 검사")
        print(f"- {result['passed']}개 통과 (manifest 추가됨)")
        if result['failed'] > 0:
            failed_str = ", ".join(result['failed_details'][:5])
            if result['failed'] > 5:
                failed_str += f" 등 {result['failed']}개 실패"
            print(f"- {result['failed']}개 실패: {failed_str}")
        return
    orchestrator = ResearchAutomationOrchestrator(settings)
    if args.command == "daily":
        result = orchestrator.run_daily(date.fromisoformat(args.date))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    while True:
        now = datetime.now(SEOUL)
        target = now.replace(hour=23, minute=0, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        time.sleep((target - now).total_seconds())
        orchestrator.run_daily(datetime.now(SEOUL).date())


def _kakao_auth(settings: OrchestratorSettings) -> None:
    store = KakaoTokenStore(settings.state_root / "kakao_tokens.json")
    notifier = KakaoNotifier(
        rest_api_key=settings.kakao_rest_api_key,
        redirect_uri=settings.kakao_redirect_uri,
        client_secret=settings.kakao_client_secret,
        token_store=store,
    )
    authorization_url, expected_state = notifier.authorization_url()
    parsed = urlparse(settings.kakao_redirect_uri)
    if parsed.hostname not in {"localhost", "127.0.0.1"}:
        raise ValueError("kakao-auth CLI는 localhost redirect URI만 지원합니다.")
    result: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            query = parse_qs(urlparse(self.path).query)
            if query.get("state", [""])[0] != expected_state:
                self.send_error(400, "state mismatch")
                return
            result["code"] = query.get("code", [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("Kakao 인증 완료. 창을 닫아도 됩니다.".encode())

        def log_message(self, _format: str, *args: object) -> None:
            return

    server = HTTPServer((parsed.hostname or "localhost", parsed.port or 8765), Handler)
    webbrowser.open(authorization_url)
    print(authorization_url)
    server.handle_request()
    if not result.get("code"):
        raise RuntimeError("Kakao 인가 코드를 받지 못했습니다.")
    notifier.exchange_code(result["code"])
    print("Kakao 토큰을 안전한 로컬 상태 파일에 저장했습니다.")


if __name__ == "__main__":
    main()
