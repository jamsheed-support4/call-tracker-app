"""Recordings as files in one local directory (for Docker / local development).

Each key is a plain file name in that directory. The content type is kept in a
hidden sidecar file next to it (".<key>.type"). Keys may not start with a dot,
so neither sidecars nor in-progress temp files can collide with a real key.
"""
import io
import os
import shutil
import tempfile
from typing import BinaryIO

from app.storage.base import FileNotFound, StorageBackend, StoredFile, StoredStream

DEFAULT_CONTENT_TYPE = "application/octet-stream"


class UnsafeKey(ValueError):
    """The key isn't a plain file name (it could reach outside the directory)."""


class LocalStorage(StorageBackend):
    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    # ---------- paths ----------

    def _path(self, key: str) -> str:
        if (
            not isinstance(key, str)
            or not key
            or key.startswith(".")          # "..", ".", hidden files, our sidecars/temp files
            or ".." in key
            or "/" in key or "\\" in key
            or ":" in key                   # Windows drive ("C:x") and stream names
            or "\0" in key
            or os.path.isabs(key)
        ):
            raise UnsafeKey(key)
        path = os.path.join(self.root, key)
        # Belt and braces: the file must sit directly in the root directory.
        if os.path.dirname(os.path.abspath(path)) != self.root:
            raise UnsafeKey(key)
        return path

    def _type_path(self, key: str) -> str:
        return os.path.join(self.root, f".{key}.type")

    def _write_atomic(self, path: str, fileobj: BinaryIO) -> None:
        """Write to a temp file in the same directory, then rename it over
        `path`: a crash leaves either the old file or the new one, never half."""
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as f:
                shutil.copyfileobj(fileobj, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    # ---------- StorageBackend ----------

    def put(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        path = self._path(key)
        self._write_atomic(path, fileobj)
        type_bytes = (content_type or DEFAULT_CONTENT_TYPE).encode("utf-8")
        self._write_atomic(self._type_path(key), io.BytesIO(type_bytes))

    def _content_type(self, key: str) -> str:
        try:
            with open(self._type_path(key), "rb") as f:
                return f.read().decode("utf-8").strip() or DEFAULT_CONTENT_TYPE
        except FileNotFoundError:
            return DEFAULT_CONTENT_TYPE

    def get(self, key: str) -> StoredFile:
        path = self._path(key)
        try:
            with open(path, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            raise FileNotFound(key) from None
        return StoredFile(data=data, content_type=self._content_type(key))

    def open(self, key: str) -> StoredStream:
        path = self._path(key)
        try:
            f = open(path, "rb")
        except FileNotFoundError:
            raise FileNotFound(key) from None
        try:
            size = os.fstat(f.fileno()).st_size
            return StoredStream(body=f, size=size, content_type=self._content_type(key))
        except BaseException:
            f.close()
            raise

    def delete(self, key: str) -> None:
        for path in (self._path(key), self._type_path(key)):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass

    def exists(self, key: str) -> bool:
        return os.path.isfile(self._path(key))
