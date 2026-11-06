"""Backend selection: STORAGE_BACKEND picks the backend; unset means S3."""
import os

import pytest
from pydantic import ValidationError

from app.core.config import StorageSettings
from app.storage import StorageBackend, build_storage
from app.storage.local import LocalStorage
from app.storage.s3 import S3Storage


def settings(monkeypatch, **env):
    for var in ("STORAGE_BACKEND", "LOCAL_STORAGE_DIR"):
        monkeypatch.delenv(var, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return StorageSettings(_env_file=None)


def test_default_is_s3(monkeypatch):
    s = settings(monkeypatch)
    assert s.storage_backend == "s3"
    assert isinstance(build_storage(s), S3Storage)


def test_local(monkeypatch, tmp_path):
    s = settings(monkeypatch, STORAGE_BACKEND="local", LOCAL_STORAGE_DIR=str(tmp_path / "rec"))
    store = build_storage(s)
    assert isinstance(store, LocalStorage)
    assert store.root == os.path.abspath(tmp_path / "rec")


def test_unknown_backend_is_rejected(monkeypatch):
    with pytest.raises(ValidationError):
        settings(monkeypatch, STORAGE_BACKEND="ftp")


def test_backends_implement_the_interface():
    assert issubclass(S3Storage, StorageBackend)
    assert issubclass(LocalStorage, StorageBackend)
