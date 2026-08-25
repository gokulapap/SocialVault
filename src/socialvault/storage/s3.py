"""S3 / S3-compatible (MinIO) storage backend.

`boto3` is an optional dependency; import is deferred so the rest of the
system runs without it.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, cast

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
            import boto3
        except ImportError as e:  # pragma: no cover
            raise StorageError("S3 backend requires boto3 (`pip install socialvault[s3]`)") from e
        self.bucket = bucket
        # Typed as Any so the dynamic boto3 method surface stops fighting mypy.
        self._client: Any = boto3.client("s3", endpoint_url=endpoint, region_name=region)

    @staticmethod
    def _validate_path(path: str) -> None:
        if not path or path.startswith("/") or ".." in path.split("/"):
            raise StorageError(f"unsafe path: {path!r}")

    def put(self, path: str, data: bytes, *, immutable: bool = False) -> None:
        self._validate_path(path)
        extra: dict[str, Any] = {}
        if immutable:
            # Conditional creation is atomic. Unlike a HEAD-then-PUT check,
            # two workers cannot both win the same immutable key.
            extra["IfNoneMatch"] = "*"
        try:
            self._client.put_object(Bucket=self.bucket, Key=path, Body=data, **extra)
        except Exception as e:
            response = getattr(e, "response", {})
            error = response.get("Error", {}) if isinstance(response, dict) else {}
            metadata = response.get("ResponseMetadata", {}) if isinstance(response, dict) else {}
            status = metadata.get("HTTPStatusCode")
            if immutable and (
                status in {409, 412}
                or error.get("Code") in {"PreconditionFailed", "ConditionalRequestConflict"}
            ):
                raise RawImmutabilityViolation(f"cannot overwrite immutable path: {path}") from None
            raise StorageError(f"s3 put failed: {path}") from e

    def get(self, path: str) -> bytes:
        self._validate_path(path)
        try:
            obj = self._client.get_object(Bucket=self.bucket, Key=path)
            return cast(bytes, obj["Body"].read())
        except Exception as e:
            raise StorageError(f"s3 get failed: {path}") from e

    def exists(self, path: str) -> bool:
        self._validate_path(path)
        try:
            self._client.head_object(Bucket=self.bucket, Key=path)
            return True
        except Exception as e:
            response = getattr(e, "response", {})
            error = response.get("Error", {}) if isinstance(response, dict) else {}
            metadata = response.get("ResponseMetadata", {}) if isinstance(response, dict) else {}
            if metadata.get("HTTPStatusCode") == 404 or error.get("Code") in {
                "404",
                "NoSuchKey",
                "NotFound",
            }:
                return False
            raise StorageError(f"s3 exists check failed: {path}") from e

    def delete(self, path: str) -> None:
        self._validate_path(path)
        if "raw" in path.split("/"):
            raise RawImmutabilityViolation(f"refusing to delete immutable RAW path: {path}")
        try:
            self._client.delete_object(Bucket=self.bucket, Key=path)
        except Exception as e:
            raise StorageError(f"s3 delete failed: {path}") from e

    def list(self, prefix: str) -> Iterator[str]:
        if prefix:
            self._validate_path(prefix.rstrip("/"))
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            try:
                resp = self._client.list_objects_v2(**kwargs)
            except Exception as e:
                raise StorageError(f"s3 list failed: {prefix}") from e
            for o in resp.get("Contents", []) or []:
                yield o["Key"]
            if not resp.get("IsTruncated"):
                return
            token = resp.get("NextContinuationToken")

    def signed_url(self, path: str, *, expires_seconds: int = 300) -> str:
        self._validate_path(path)
        try:
            return cast(
                str,
                self._client.generate_presigned_url(
                    "get_object",
                    Params={"Bucket": self.bucket, "Key": path},
                    ExpiresIn=expires_seconds,
                ),
            )
        except Exception as e:
            raise StorageError(f"s3 signed URL failed: {path}") from e
