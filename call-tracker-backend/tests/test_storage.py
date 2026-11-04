"""app.storage.storage.download_file: a missing object is FileNotFound, every
other storage failure is raised unchanged. Uses a stub S3 client, never a bucket."""
import io

import pytest
from botocore.exceptions import ClientError

from app.storage import storage
from app.storage.storage import download_file as real_download_file  # before conftest's fake


class StubClient:
    def __init__(self, error_code=None):
        self.error_code = error_code

    def get_object(self, Bucket, Key):
        if self.error_code:
            raise ClientError({"Error": {"Code": self.error_code, "Message": "x"}}, "GetObject")
        return {"Body": io.BytesIO(b"audio")}


def use(monkeypatch, client):
    monkeypatch.setattr(storage, "_client_", lambda: client)


def test_download_returns_bytes(monkeypatch):
    use(monkeypatch, StubClient())
    assert real_download_file("k.m4a") == b"audio"


@pytest.mark.parametrize("code", ["NoSuchKey", "NotFound", "404"])
def test_missing_object_is_file_not_found(monkeypatch, code):
    use(monkeypatch, StubClient(code))
    with pytest.raises(storage.FileNotFound):
        real_download_file("k.m4a")


@pytest.mark.parametrize("code", ["AccessDenied", "NoSuchBucket", "InternalError"])
def test_other_errors_pass_through(monkeypatch, code):
    use(monkeypatch, StubClient(code))
    with pytest.raises(ClientError) as e:
        real_download_file("k.m4a")
    assert not isinstance(e.value, storage.FileNotFound)
