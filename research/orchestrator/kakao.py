"""Kakao OAuth와 관리자 알림."""

from __future__ import annotations

import json
import os
import secrets
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


class KakaoTokenStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> dict[str, Any]:
        if self.path.is_file():
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                return payload
        return {}

    def write(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, self.path)


class KakaoNotifier:
    def __init__(
        self,
        *,
        rest_api_key: str,
        redirect_uri: str,
        token_store: KakaoTokenStore,
        client_secret: str | None = None,
        request: Any = urllib.request.urlopen,
    ) -> None:
        self.rest_api_key = rest_api_key
        self.redirect_uri = redirect_uri
        self.client_secret = client_secret
        self.token_store = token_store
        self.request = request

    def authorization_url(self, state: str | None = None) -> tuple[str, str]:
        state = state or secrets.token_urlsafe(24)
        query = urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": self.rest_api_key,
                "redirect_uri": self.redirect_uri,
                "scope": "talk_message",
                "state": state,
            }
        )
        return f"https://kauth.kakao.com/oauth/authorize?{query}", state

    def exchange_code(self, code: str) -> dict[str, Any]:
        return self._token_request(
            {
                "grant_type": "authorization_code",
                "client_id": self.rest_api_key,
                "redirect_uri": self.redirect_uri,
                "code": code,
            }
        )

    def refresh(self) -> dict[str, Any]:
        current = self.token_store.read()
        refresh_token = current.get("refresh_token")
        if not refresh_token:
            raise RuntimeError("Kakao refresh token이 없습니다.")
        updated = self._token_request(
            {
                "grant_type": "refresh_token",
                "client_id": self.rest_api_key,
                "refresh_token": refresh_token,
            },
            merge=current,
        )
        return updated

    def send_admin_alert(self, title: str, message: str) -> None:
        token = self.token_store.read().get("access_token")
        if not token:
            raise RuntimeError("Kakao access token이 없습니다.")
        template = {
            "object_type": "text",
            "text": f"[StockPulse] {title}\n{message}"[:1000],
            "link": {
                "web_url": "https://developers.kakao.com",
                "mobile_web_url": "https://developers.kakao.com",
            },
            "button_title": "확인",
        }
        body = urllib.parse.urlencode(
            {"template_object": json.dumps(template, ensure_ascii=False)}
        ).encode()
        request = urllib.request.Request(
            "https://kapi.kakao.com/v2/api/talk/memo/default/send",
            data=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": (
                    "application/x-www-form-urlencoded;charset=utf-8"
                ),
            },
            method="POST",
        )
        try:
            with self.request(request, timeout=10) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except Exception:
            refreshed = self.refresh()
            token = refreshed["access_token"]
            request.headers["Authorization"] = f"Bearer {token}"
            with self.request(request, timeout=10) as response:
                payload = json.loads(response.read().decode("utf-8"))
        if payload.get("result_code") != 0:
            raise RuntimeError(f"Kakao 관리자 알림 실패: {payload}")

    def _token_request(
        self,
        params: dict[str, str],
        *,
        merge: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self.client_secret:
            params["client_secret"] = self.client_secret
        request = urllib.request.Request(
            "https://kauth.kakao.com/oauth/token",
            data=urllib.parse.urlencode(params).encode(),
            headers={
                "Content-Type": (
                    "application/x-www-form-urlencoded;charset=utf-8"
                )
            },
            method="POST",
        )
        with self.request(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict) or "access_token" not in payload:
            raise RuntimeError(f"Kakao 토큰 발급 실패: {payload}")
        result = {**(merge or {}), **payload}
        self.token_store.write(result)
        return result
