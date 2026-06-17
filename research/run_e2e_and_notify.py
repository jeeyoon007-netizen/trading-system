"""KIS 모의투자 E2E 테스트 자동 실행 및 카카오톡 알림 스크립트."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# Add current directory to path
research_dir = Path(__file__).resolve().parent
sys.path.append(str(research_dir))

from orchestrator.config import OrchestratorSettings
from orchestrator.kakao import KakaoNotifier, KakaoTokenStore
from orchestrator.slack import SlackNotifier
from orchestrator.notifier import NotificationManager

SEOUL = ZoneInfo("Asia/Seoul")


def load_env_manually(env_path: Path) -> None:
    if env_path.is_file():
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, val = line.split("=", 1)
                    os.environ[key.strip()] = val.strip().strip("'\"")


def main() -> None:
    # 1. 환경변수 로드 및 설정
    load_env_manually(research_dir / ".env")
    
    # E2E 테스트용 환경변수 맵핑
    os.environ["KIS_PAPER_E2E"] = "1"
    os.environ["KIS_APP_KEY"] = os.environ.get("KIS_MOCK_APP_KEY", "")
    os.environ["KIS_APP_SECRET"] = os.environ.get("KIS_MOCK_APP_SECRET", "")
    os.environ["KIS_ACCOUNT_NUMBER"] = os.environ.get("KIS_MOCK_ACCOUNT", "")
    os.environ["KIS_ACCOUNT_PRODUCT_CODE"] = os.environ.get("KIS_MOCK_ACCOUNT_PRODUCT_CODE", "01")
    os.environ["KIS_PAPER_E2E_SYMBOL"] = "005930"  # 삼성전자
    os.environ["KIS_PAPER_E2E_LIMIT_PRICE"] = "30000"  # 미체결을 유도하는 낮은 지정가
    
    # 2. 카카오 알림 설정 준비
    settings = OrchestratorSettings.from_env(research_root=research_dir)
    token_store = KakaoTokenStore(settings.state_root / "kakao_tokens.json")
    kakao_notifier = None
    if settings.kakao_rest_api_key:
        kakao_notifier = KakaoNotifier(
            rest_api_key=settings.kakao_rest_api_key,
            redirect_uri=settings.kakao_redirect_uri,
            client_secret=settings.kakao_client_secret,
            token_store=token_store,
        )
    slack_notifier = SlackNotifier(bot_token=settings.slack_bot_token) if settings.slack_bot_token else None
    notifier = NotificationManager(kakao=kakao_notifier, slack=slack_notifier)
    
    now_str = datetime.now(SEOUL).strftime("%Y-%m-%d %H:%M:%S")
    
    # 3. pytest E2E 테스트 실행
    print(f"[{now_str}] Running KIS Mock E2E tests...")
    
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_kis_paper_e2e.py", "-v"],
        cwd=research_dir,
        capture_output=True,
        text=True,
    )
    
    # 4. 결과 분석 및 알림 내용 작성
    is_success = result.returncode == 0
    status_str = "SUCCESS" if is_success else "FAIL"
    
    stdout_lines = result.stdout.splitlines()
    summary = stdout_lines[-1] if stdout_lines else "No output."
    
    details = f"- Test Time: {now_str}\n- Result: {status_str}\n- Summary: {summary}"
    
    if not is_success:
        # 실패 시 에러 내용 일부 첨부
        err_msg = result.stderr if result.stderr else result.stdout
        err_tail = "\n".join(err_msg.splitlines()[-15:])
        details += f"\n\n[Error Log]\n{err_tail}"
        
    try:
        print(details)
    except UnicodeEncodeError:
        print(details.encode('utf-8', errors='replace').decode('cp949', errors='replace'))

    
    # 5. 카카오톡 발송
    try:
        notifier.notify_paper("모의투자 E2E 자동 테스트 결과", details)
        print("알림 전송 완료!")
    except Exception as e:
        print(f"알림 전송 실패: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
