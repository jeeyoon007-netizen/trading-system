"""실전 자격 증명과 주문 계열 요청을 차단한다."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from typing import Any


FORBIDDEN_ENV = {
    "KIS_APP_KEY",
    "KIS_APP_SECRET",
    "KIS_ACCOUNT",
    "KIS_ACCOUNT_NUMBER",
    "KIS_REAL_APP_KEY",
    "KIS_REAL_APP_SECRET",
}
FORBIDDEN_PAYLOAD_WORDS = {
    "order",
    "correct",
    "cancel",
    "주문",
    "정정",
    "취소",
}


def assert_paper_only_environment() -> None:
    detected = sorted(
        name for name in FORBIDDEN_ENV if os.getenv(name, "").strip()
    )
    if detected:
        raise RuntimeError(
            "실전 KIS 자격 증명이 감지되어 오케스트레이터를 종료합니다: "
            + ", ".join(detected)
        )


def assert_research_payload(payload: Any) -> None:
    for value in _flatten(payload):
        lowered = value.lower()
        if any(word in lowered for word in FORBIDDEN_PAYLOAD_WORDS):
            raise PermissionError("주문 계열 요청은 연구 오케스트레이터에서 금지됩니다.")


def _flatten(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        values: list[str] = []
        for key, item in value.items():
            values.extend(_flatten(str(key)))
            values.extend(_flatten(item))
        return values
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        values = []
        for item in value:
            values.extend(_flatten(item))
        return values
    return []
