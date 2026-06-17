"""Supabase 연구 자동화 메타데이터 저장."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any


class AutomationMetadataStore:
    def __init__(
        self,
        *,
        url: str,
        api_key: str,
        access_token: str,
        request: Any = urllib.request.urlopen,
    ) -> None:
        self.url = url.rstrip("/")
        self.api_key = api_key
        self.access_token = access_token
        self.request = request

    def start_run(self, business_date: str, symbol_count: int) -> str:
        rows = self._request(
            "POST",
            "research_automation_runs",
            body={
                "business_date": business_date,
                "status": "running",
                "symbol_count": symbol_count,
            },
            prefer="return=representation",
        )
        return str(rows[0]["id"])

    def record_quality(
        self,
        *,
        run_id: str,
        report: dict[str, Any],
        manifest_path: str,
        manifest_sha256: str,
    ) -> None:
        self._request(
            "POST",
            "data_quality_reports",
            body={
                "automation_run_id": run_id,
                "business_date": report["business_date"],
                "code_mismatch_rate": report["code_mismatch_rate"],
                "max_supply_error_rate": report["max_supply_error_rate"],
                "missing_symbols": report["missing_supply_symbols"],
                "input_coverage_rate": report["input_coverage_rate"],
                "missing_input_symbols": report["missing_input_symbols"],
                "qa_pass": report["qa_pass"],
                "manifest_path": manifest_path,
                "manifest_sha256": manifest_sha256,
            },
        )

    def record_event(
        self,
        *,
        run_id: str,
        event_type: str,
        severity: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self._request(
            "POST",
            "research_automation_events",
            body={
                "automation_run_id": run_id,
                "event_type": event_type,
                "severity": severity,
                "message": message[:500],
                "details": details or {},
            },
        )

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        qa_pass: bool | None,
        research_run_id: str | None,
        promotion: dict[str, Any] | None,
        error: Exception | None = None,
    ) -> None:
        body = {
            "status": status,
            "qa_pass": qa_pass,
            "research_run_id": research_run_id,
            "champion_promoted": bool(promotion and promotion.get("promoted")),
            "paper_deployment_id": (
                promotion.get("paper_deployment_id")
                if promotion
                else None
            ),
            "error_code": type(error).__name__ if error else None,
            "error_message": str(error)[:500] if error else None,
            "finished_at": _utc_now(),
        }
        self._request(
            "PATCH",
            "research_automation_runs",
            query={"id": f"eq.{run_id}"},
            body=body,
        )

    def _request(
        self,
        method: str,
        resource: str,
        *,
        query: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        prefer: str = "return=minimal",
    ) -> Any:
        endpoint = f"{self.url}/rest/v1/{resource}"
        if query:
            endpoint += f"?{urllib.parse.urlencode(query)}"
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers={
                "apikey": self.api_key,
                "authorization": f"Bearer {self.access_token}",
                "content-type": "application/json",
                "prefer": prefer,
            },
            method=method,
        )
        with self.request(request, timeout=10) as response:
            payload = response.read()
        return json.loads(payload.decode("utf-8")) if payload else None


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
