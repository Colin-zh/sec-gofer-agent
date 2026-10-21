"""S3-compatible object storage for uploaded knowledge originals."""

from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path
from typing import Protocol

from sec.config import KnowledgeObjectStorageSettings


class ObjectClient(Protocol):
    def put_object(self, **kwargs: object) -> object: ...

    def delete_object(self, **kwargs: object) -> object: ...

    def head_bucket(self, **kwargs: object) -> object: ...


class KnowledgeObjectStore:
    """Store original upload bytes without creating a local file."""

    def __init__(
        self,
        settings: KnowledgeObjectStorageSettings,
        *,
        client: ObjectClient | None = None,
    ) -> None:
        if not settings.bucket:
            raise ValueError(
                "database knowledge mode requires SEC_KNOWLEDGE_S3_BUCKET"
            )
        self._settings = settings
        self._client = client or self._create_client(settings)

    @staticmethod
    def _create_client(settings: KnowledgeObjectStorageSettings) -> ObjectClient:
        try:
            import boto3
            from botocore.config import Config as BotoConfig
        except ImportError as exc:
            raise RuntimeError(
                "database knowledge mode requires the 'knowledge' extra "
                "for S3-compatible object storage"
            ) from exc

        credentials: dict[str, str] = {}
        if settings.access_key_id and settings.secret_access_key:
            credentials = {
                "aws_access_key_id": settings.access_key_id,
                "aws_secret_access_key": settings.secret_access_key,
            }
        if settings.session_token:
            credentials["aws_session_token"] = settings.session_token
        return boto3.client(
            "s3",
            endpoint_url=settings.endpoint_url,
            region_name=settings.region,
            config=BotoConfig(
                signature_version="s3v4",
                s3={"addressing_style": "path"} if settings.endpoint_url else {},
            ),
            **credentials,
        )

    def key_for(
        self,
        *,
        workspace: str,
        source_id: str,
        document_id: str,
        filename: str,
    ) -> str:
        workspace_key = hashlib.sha256(workspace.encode("utf-8")).hexdigest()
        suffix = Path(filename).suffix.casefold()
        return (
            f"{self._settings.prefix.strip('/')}/workspaces/{workspace_key}/"
            f"sources/{source_id}/{document_id}{suffix}"
        )

    def upload(self, key: str, content: bytes, filename: str) -> None:
        self._client.put_object(
            Bucket=self._settings.bucket,
            Key=key,
            Body=content,
            ContentType=mimetypes.guess_type(filename)[0] or "application/octet-stream",
        )

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._settings.bucket, Key=key)

    def healthcheck(self) -> None:
        self._client.head_bucket(Bucket=self._settings.bucket)


__all__ = ["KnowledgeObjectStore", "ObjectClient"]
