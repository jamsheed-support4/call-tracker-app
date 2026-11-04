"""Recording storage. Services call get_storage() and use only the
StorageBackend interface; STORAGE_BACKEND (app.core.config) picks the backend."""
import os
from functools import lru_cache

from app.core.config import StorageSettings, storage_settings
from app.storage.base import FileNotFound, StorageBackend, StoredFile, StoredStream

__all__ = ["FileNotFound", "StorageBackend", "StoredFile", "StoredStream", "get_storage"]

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def build_storage(settings: StorageSettings) -> StorageBackend:
    if settings.storage_backend == "local":
        from app.storage.local import LocalStorage
        return LocalStorage(settings.local_storage_dir or os.path.join(_BACKEND_DIR, "recordings"))
    from app.storage.s3 import S3Storage
    return S3Storage.from_env()


@lru_cache(maxsize=1)
def get_storage() -> StorageBackend:
    """The configured storage backend (one shared instance)."""
    return build_storage(storage_settings)
