"""Cloudflare R2 Private 버킷 어댑터."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any


class R2Archive:
    def __init__(
        self,
        *,
        account_id: str,
        access_key_id: str,
        secret_access_key: str,
        bucket: str,
        prefix: str = "paper",
        client: Any | None = None,
    ) -> None:
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        if client is None:
            try:
                import boto3
            except ImportError as exc:
                raise RuntimeError(
                    "R2 사용에는 boto3 설치가 필요합니다: pip install -e ."
                ) from exc
            client = boto3.client(
                "s3",
                endpoint_url=(
                    f"https://{account_id}.r2.cloudflarestorage.com"
                ),
                region_name="auto",
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
            )
        self.client = client

    def upload_file(
        self,
        source: Path,
        logical_key: str,
        *,
        content_type: str,
    ) -> dict[str, str]:
        payload = source.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        key = self._key(logical_key)
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=payload,
            ContentType=content_type,
            Metadata={"sha256": digest},
        )
        head = self.client.head_object(Bucket=self.bucket, Key=key)
        actual = head.get("Metadata", {}).get("sha256")
        if actual != digest:
            raise IOError(f"R2 SHA-256 검증 실패: {key}")
        return {"key": key, "sha256": digest}

    def _key(self, logical_key: str) -> str:
        cleaned = logical_key.strip("/")
        if not cleaned or ".." in cleaned.split("\\") or ".." in cleaned.split("/"):
            raise ValueError("유효하지 않은 R2 logical key입니다.")
        return f"{self.prefix}/{cleaned}" if self.prefix else cleaned
