"""LocalStorage against a real temporary directory."""
import io
import os

import pytest

from app.storage import FileNotFound, StorageBackend
from app.storage.local import LocalStorage, UnsafeKey


@pytest.fixture
def store(tmp_path):
    return LocalStorage(str(tmp_path / "recordings"))


def temp_files(store):
    return [n for n in os.listdir(store.root) if n.startswith(".tmp-")]


def test_is_a_storage_backend(store):
    assert isinstance(store, StorageBackend)


def test_creates_its_directory(tmp_path):
    LocalStorage(str(tmp_path / "a" / "b"))
    assert (tmp_path / "a" / "b").is_dir()


def test_put_get_roundtrip(store):
    store.put("abc.m4a", io.BytesIO(b"audio"), "audio/mp4")
    got = store.get("abc.m4a")
    assert (got.data, got.content_type) == (b"audio", "audio/mp4")
    with open(os.path.join(store.root, "abc.m4a"), "rb") as f:
        assert f.read() == b"audio"  # a plain file named by the key


def test_put_replaces(store):
    store.put("k.mp3", io.BytesIO(b"old"), "audio/mpeg")
    store.put("k.mp3", io.BytesIO(b"new!"), "audio/x-new")
    assert store.get("k.mp3") == (b"new!", "audio/x-new")


def test_put_leaves_no_temp_files(store):
    store.put("k.m4a", io.BytesIO(b"a"), "audio/mp4")
    assert temp_files(store) == []


def test_failed_write_keeps_old_file_and_no_temp(store):
    store.put("k.m4a", io.BytesIO(b"old"), "audio/mp4")

    class Broken(io.RawIOBase):
        def readable(self):
            return True

        def readinto(self, b):
            raise IOError("connection dropped mid-upload")

    with pytest.raises(IOError):
        store.put("k.m4a", Broken(), "audio/mp4")
    assert store.get("k.m4a").data == b"old"
    assert temp_files(store) == []


def test_exists(store):
    assert store.exists("k.m4a") is False
    store.put("k.m4a", io.BytesIO(b"a"), "audio/mp4")
    assert store.exists("k.m4a") is True


def test_delete(store):
    store.put("k.m4a", io.BytesIO(b"a"), "audio/mp4")
    store.delete("k.m4a")
    assert store.exists("k.m4a") is False
    assert os.listdir(store.root) == []  # the content-type sidecar is gone too
    with pytest.raises(FileNotFound):
        store.get("k.m4a")


def test_delete_missing_is_not_an_error(store):
    store.delete("never-there.m4a")


def test_missing_is_file_not_found(store):
    with pytest.raises(FileNotFound):
        store.get("missing.m4a")


def test_missing_sidecar_falls_back_to_octet_stream(store):
    with open(os.path.join(store.root, "k.m4a"), "wb") as f:
        f.write(b"a")
    assert store.get("k.m4a").content_type == "application/octet-stream"


UNSAFE_KEYS = [
    "", ".", "..", "../x.m4a", "..\\x.m4a", "a/b.m4a", "a\\b.m4a", "x..m4a",
    "/etc/passwd", "\\\\server\\share\\x", "C:\\x.m4a", "C:x.m4a",
    ".hidden", ".k.m4a.type", "a\0b",
]


@pytest.mark.parametrize("key", UNSAFE_KEYS)
@pytest.mark.parametrize("op", ["put", "get", "delete", "exists"])
def test_unsafe_keys_are_rejected(store, tmp_path, key, op):
    args = (key, io.BytesIO(b"x"), "audio/mp4") if op == "put" else (key,)
    with pytest.raises(UnsafeKey):
        getattr(store, op)(*args)
    # Nothing was written anywhere: not in the store, not next to it.
    assert os.listdir(store.root) == []
    assert os.listdir(tmp_path) == ["recordings"]


def test_open_streams_with_size_and_type(store):
    data = os.urandom(3000)
    store.put("k.mp3", io.BytesIO(data), "audio/mpeg")
    got = store.open("k.mp3")
    try:
        assert (got.size, got.content_type) == (3000, "audio/mpeg")
        assert got.body.read(1000) + got.body.read() == data
    finally:
        got.body.close()


def test_open_missing_is_file_not_found(store):
    with pytest.raises(FileNotFound):
        store.open("nope.m4a")


def test_open_without_sidecar_is_octet_stream(store):
    with open(os.path.join(store.root, "raw.m4a"), "wb") as f:
        f.write(b"x")
    got = store.open("raw.m4a")
    got.body.close()
    assert (got.size, got.content_type) == (1, "application/octet-stream")


@pytest.mark.parametrize("key", ["../x", ".hidden", "a/b"])
def test_open_rejects_unsafe_keys(store, key):
    with pytest.raises(UnsafeKey):
        store.open(key)


def test_put_streams_from_current_position(store):
    f = io.BytesIO(b"skip-keep")
    f.seek(5)
    store.put("k.m4a", f, "audio/mp4")
    assert store.get("k.m4a").data == b"keep"


def test_cannot_presign(store):
    store.put("a.m4a", io.BytesIO(b"x"), "audio/mp4")
    assert store.presigned_url("a.m4a", 300) is None
