from __future__ import annotations

import pytest

from socialvault.core.exceptions import RawImmutabilityViolation, StorageError
from socialvault.storage.s3 import S3Storage


class FakeClientError(Exception):
    def __init__(self, status: int, code: str) -> None:
        self.response = {
            "ResponseMetadata": {"HTTPStatusCode": status},
            "Error": {"Code": code},
        }


class FakeS3Client:
    def __init__(self) -> None:
        self.put_calls: list[dict] = []
        self.put_error: Exception | None = None
        self.head_error: Exception | None = None

    def put_object(self, **kwargs) -> None:
        if self.put_error:
            raise self.put_error
        self.put_calls.append(kwargs)

    def head_object(self, **_kwargs) -> None:
        if self.head_error:
            raise self.head_error


def _storage(client: FakeS3Client) -> S3Storage:
    storage = object.__new__(S3Storage)
    storage.bucket = "test"
    storage._client = client
    return storage


def test_immutable_put_uses_atomic_conditional_creation():
    client = FakeS3Client()
    storage = _storage(client)

    storage.put("vault/u/raw/demo/text/id/raw.json", b"payload", immutable=True)

    assert client.put_calls[0]["IfNoneMatch"] == "*"


def test_immutable_precondition_failure_is_typed():
    client = FakeS3Client()
    client.put_error = FakeClientError(412, "PreconditionFailed")
    storage = _storage(client)

    with pytest.raises(RawImmutabilityViolation):
        storage.put("vault/u/raw/demo/text/id/raw.json", b"payload", immutable=True)


def test_exists_does_not_hide_auth_failures():
    client = FakeS3Client()
    client.head_error = FakeClientError(403, "AccessDenied")
    storage = _storage(client)

    with pytest.raises(StorageError):
        storage.exists("vault/u/index/items.json")
