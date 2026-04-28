"""S3 / S3-compatible (MinIO) storage backend.

`boto3` is an optional dependency; import is deferred so the rest of the
system runs without it.
"""
from __future__ import annotations

from typing import Any, Iterator

from ..core.exceptions import RawImmutabilityViolation, StorageError
from .base import StorageBackend


class S3Storage(StorageBackend):
    def __init__(
        self,
        bucket: str,
        endpoint: str | None = None,
        region: str = "us-east-1",
    ) -> None:
        try:
            import boto3  # type: ignore
        except ImportError as e:  # pragma: no cover
            raise StorageError("S3 backend requires boto3 (`pip install socialvault[s3]`)") from e
        self.bucket = bucket
        # Typed as Any so the dynamic boto3 method surface stops fighting mypy.
        self._client: Any = boto3.client(  # type: ignore[no-untyped-call]
            "s3", endpoint_url=endpoint, region_name=region
        )

    def put(self, path: str, data: bytes, *, immutable: bool = False) -> None:
        if immutable and self.exists(path):
            raise RawImmutabilityViolation(f"cannot overwrite immutable path: {path}")
        extra: dict = {}
        if immutable:
            # Object Lock / WORM headers when bucket is configured for it
            extra["ObjectLockMode"] = "COMPLIANCE"
        self._client.put_object(Bucket=self.bucket, Key=path, Body=data, **extra)

    def get(self, path: str) -> bytes:
        try:
            obj = self._client.get_object(Bucket=self.bucket, Key=path)
            return obj["Body"].read()
        except Exception as e:  # noqa: BLE001
            raise StorageError(f"s3 get failed: {path}") from e

    def exists(self, path: str) -> bool:
        try:
            self._client.head_object(Bucket=self.bucket, Key=path)
            return True
        except Exception:
            return False

    def delete(self, path: str) -> None:
        # S3 Object Lock will refuse delete on RAW paths automatically when
        # the bucket is configured. The application-level guard belongs in
        # RawWriter, not here.
        self._client.delete_object(Bucket=self.bucket, Key=path)

    def list(self, prefix: str) -> Iterator[str]:
        token: str | None = None
        while True:
            kwargs: dict = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            resp = self._client.list_objects_v2(**kwargs)
            for o in resp.get("Contents", []) or []:
                yield o["Key"]
            if not resp.get("IsTruncated"):
                return
            token = resp.get("NextContinuationToken")

    def signed_url(self, path: str, *, expires_seconds: int = 300) -> str:
        return self._client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": path},
            ExpiresIn=expires_seconds,
        )
