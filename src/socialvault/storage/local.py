"""Local-filesystem storage backend.

The `immutable=True` write uses `O_EXCL | O_CREAT | O_WRONLY` so that two
parallel ingest workers cannot trample each other, and so a corrupt
re-attempt cannot silently overwrite the source-of-truth payload.
"""
from __future__ import annotations

import errno
import os
from pathlib import Path
from typing import Iterator
from urllib.parse import quote

from ..core.exceptions import RawImmutabilityViolation, StorageError
from .base import StorageBackend


class LocalStorage(StorageBackend):
    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    # --- internal -----------------------------------------------------------

    def _abs(self, path: str) -> Path:
        if path.startswith("/") or ".." in path.split("/"):
            raise StorageError(f"unsafe path: {path!r}")
        return self.root / path

    # --- StorageBackend -----------------------------------------------------

    def put(self, path: str, data: bytes, *, immutable: bool = False) -> None:
        target = self._abs(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if immutable:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            try:
                fd = os.open(target, flags, 0o644)
            except OSError as e:
                if e.errno == errno.EEXIST:
                    raise RawImmutabilityViolation(
                        f"cannot overwrite immutable path: {path}"
                    ) from None
                raise StorageError(str(e)) from e
            try:
                os.write(fd, data)
            finally:
                os.close(fd)
            # readonly bit on top of O_EXCL — belt + suspenders
            os.chmod(target, 0o444)
        else:
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, target)

    def get(self, path: str) -> bytes:
        try:
            return self._abs(path).read_bytes()
        except FileNotFoundError as e:
            raise StorageError(f"missing: {path}") from e

    def exists(self, path: str) -> bool:
        return self._abs(path).exists()

    def delete(self, path: str) -> None:
        p = self._abs(path)
        # If the file is read-only (immutable RAW), we still refuse — only
        # the processed layer should call delete.
        if p.exists() and not os.access(p, os.W_OK):
            raise RawImmutabilityViolation(
                f"refusing to delete read-only path: {path}"
            )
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
        return "file://" + quote(str(self._abs(path)))
