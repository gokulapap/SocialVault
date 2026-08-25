"""Local-filesystem storage backend.

An `immutable=True` write is completed and fsynced in a temporary file, then
atomically hard-linked into place. The link fails if the target already exists,
so a retry cannot overwrite the source-of-truth payload.
"""

from __future__ import annotations

import errno
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

from ..core.exceptions import RawImmutabilityViolation, StorageError
from .base import StorageBackend


class LocalStorage(StorageBackend):
    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    # --- internal -----------------------------------------------------------

    def _abs(self, path: str) -> Path:
        if not path or path.startswith("/") or ".." in path.split("/"):
            raise StorageError(f"unsafe path: {path!r}")
        return self.root / path

    @staticmethod
    def _is_raw_path(path: str) -> bool:
        return "raw" in path.split("/")

    @staticmethod
    def _write_fd(fd: int, data: bytes) -> None:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

    # --- StorageBackend -----------------------------------------------------

    def put(self, path: str, data: bytes, *, immutable: bool = False) -> None:
        target = self._abs(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
        )
        tmp = Path(tmp_name)
        if immutable:
            try:
                self._write_fd(fd, data)
                os.chmod(tmp, 0o444)
                os.link(tmp, target)
            except FileExistsError:
                raise RawImmutabilityViolation(f"cannot overwrite immutable path: {path}") from None
            except OSError as e:
                if e.errno == errno.EEXIST:
                    raise RawImmutabilityViolation(
                        f"cannot overwrite immutable path: {path}"
                    ) from None
                raise StorageError(str(e)) from e
            finally:
                tmp.unlink(missing_ok=True)
        else:
            try:
                self._write_fd(fd, data)
                os.replace(tmp, target)
            except OSError as e:
                raise StorageError(str(e)) from e
            finally:
                tmp.unlink(missing_ok=True)

    def get(self, path: str) -> bytes:
        try:
            return self._abs(path).read_bytes()
        except FileNotFoundError as e:
            raise StorageError(f"missing: {path}") from e

    def exists(self, path: str) -> bool:
        return self._abs(path).exists()

    def delete(self, path: str) -> None:
        p = self._abs(path)
        if self._is_raw_path(path):
            raise RawImmutabilityViolation(f"refusing to delete immutable RAW path: {path}")
        try:
            p.unlink()
        except FileNotFoundError:
            return

    def list(self, prefix: str) -> Iterator[str]:
        base = self._abs(prefix) if prefix else self.root
        if not base.exists():
            return
        for p in base.rglob("*"):
            if p.is_file():
                yield str(p.relative_to(self.root))

    def signed_url(self, path: str, *, expires_seconds: int = 300) -> str:
        # Local backend has no real "signing" — return a file:// URL. The API
        # layer only ever calls this in dev. In prod use S3.
        del expires_seconds
        return self._abs(path).as_uri()
