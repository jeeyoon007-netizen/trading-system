import json
import logging
import os
from pathlib import Path
from typing import Any, Dict

import requests

logger = logging.getLogger(__name__)

def load_env(path: Path) -> dict[str, str]:
    """간단한 .env 파서"""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values

class SupabaseUploader:
    def __init__(self, env_path: Path = Path("research/.env")):
        # 파이썬 실행 위치가 프로젝트 루트이거나 research 폴더일 수 있으므로 동적 처리
        if not env_path.exists():
            env_path = Path(".env")
        
        env = load_env(env_path)
        self.url = env.get("SUPABASE_URL", "").rstrip("/")
        self.key = env.get("SUPABASE_SERVICE_ROLE_KEY", "")
        
        if not self.url or not self.key:
            logger.warning("Supabase 환경변수(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)가 없어 업로드가 스킵됩니다.")
            self.enabled = False
        else:
            self.enabled = True
            
        self.headers = {
            "apikey": self.key,
            "authorization": f"Bearer {self.key}"
        }

    def upload_file_to_storage(self, bucket: str, file_path: str, object_name: str, content_type: str) -> str:
        """Storage에 파일을 업로드하고 경로(object_name) 반환"""
        if not self.enabled:
            return ""
            
        path_obj = Path(file_path)
        if not path_obj.exists():
            logger.error(f"업로드할 파일을 찾을 수 없습니다: {file_path}")
            return ""

        url = f"{self.url}/storage/v1/object/{bucket}/{object_name}"
        
        with open(path_obj, "rb") as f:
            file_data = f.read()

        upload_headers = self.headers.copy()
        upload_headers["Content-Type"] = content_type

        # Upsert: 이미 존재하면 덮어쓰기 위해 x-upsert 헤더 추가 가능하나, Supabase v1에서는 url 쿼리 파라미터로 ?upsert=true 처리하기도 함
        # 현재는 POST로 단순 생성 후 실패시 PUT 시도하거나 직접 upsert=true 사용
        try:
            response = requests.post(url, headers=upload_headers, data=file_data)
            if response.status_code == 400 and "Duplicate" in response.text:
                # 덮어쓰기 (PUT)
                response = requests.put(url, headers=upload_headers, data=file_data)
            response.raise_for_status()
            logger.info(f"Supabase Storage 업로드 성공: {bucket}/{object_name}")
            return object_name
        except Exception as e:
            logger.error(f"Supabase Storage 업로드 중 오류 발생: {e}")
            return ""

    def insert_strategy_audit(self, payload: Dict[str, Any]) -> None:
        """strategy_audits 테이블에 심사 결과 INSERT"""
        if not self.enabled:
            return
            
        url = f"{self.url}/rest/v1/strategy_audits"
        insert_headers = self.headers.copy()
        insert_headers["Content-Type"] = "application/json"
        
        try:
            response = requests.post(url, headers=insert_headers, json=payload)
            response.raise_for_status()
            logger.info(f"Supabase DB Insert 성공: strategy_audits (strategy={payload.get('strategy_name')})")
        except Exception as e:
            logger.error(f"Supabase DB Insert 중 오류 발생: {e}")

def publish_audit_results(
    strategy_name: str,
    mfi_period: int,
    stop_loss: float,
    profit_factor: float,
    sharpe_ratio: float,
    max_drawdown: float,
    trade_count: int,
    robustness_score: float,
    composite_score: float,
    status: str,
    html_path: str,
    md_path: str
):
    """최적화 스크립트 등에서 직접 호출할 수 있는 헬퍼 함수"""
    uploader = SupabaseUploader(Path("research/.env"))
    if not uploader.enabled:
        return

    # Storage Object 이름 정의
    html_object_name = f"{strategy_name}/stability_map.html"
    md_object_name = f"{strategy_name}/strategy_audit.md"
    
    uploaded_html = uploader.upload_file_to_storage("stability-maps", html_path, html_object_name, "text/html")
    uploaded_md = uploader.upload_file_to_storage("stability-maps", md_path, md_object_name, "text/markdown")
    
    payload = {
        "strategy_name": strategy_name,
        "parameter_mfi_period": mfi_period,
        "parameter_stop_loss": stop_loss,
        "profit_factor": profit_factor,
        "sharpe_ratio": sharpe_ratio,
        "max_drawdown": max_drawdown,
        "trade_count": trade_count,
        "robustness_score": robustness_score,
        "composite_score": composite_score,
        "status": status,
        "stability_map_html_path": uploaded_html,
        "audit_report_md_path": uploaded_md,
    }
    
    uploader.insert_strategy_audit(payload)
