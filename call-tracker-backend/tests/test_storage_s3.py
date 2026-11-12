"""S3Storage against botocore's Stubber: the exact S3 calls it makes (bucket,
key, body, content type) and how errors map. Never touches a real bucket."""
import io

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.response import StreamingBody
from botocore.stub import ANY, Stubber

from app.storage import FileNotFound
from app.storage.s3 import S3Storage


@pytest.fixture
def s3():
    client = boto3.client(
        "s3", region_name="ap-northeast-1",
        aws_access_key_id="test", aws_secret_access_key="test",
    )
    with Stubber(client) as stub:
        yield S3Storage(bucket="recordings", client=client), stub
        stub.assert_no_pending_responses()


def body(data):
    return StreamingBody(io.BytesIO(data), len(data))


class RecordingClient:
    """Stands in for boto3's client: records upload_fileobj calls."""

    def __init__(self):
        self.uploads = []

    def upload_fileobj(self, fileobj, bucket, key, ExtraArgs=None):
        self.uploads.append((fileobj, bucket, key, ExtraArgs))


def test_put_streams_the_file_object_with_bucket_key_and_type():
    client = RecordingClient()
    store = S3Storage(bucket="recordings", client=client)
    f = io.BytesIO(b"audio")
    store.put("abc.m4a", f, "audio/mp4")
    # The file object itself goes to boto3 (which reads it in parts), not its bytes.
    assert client.uploads == [(f, "recordings", "abc.m4a", {"ContentType": "audio/mp4"})]
    assert f.tell() == 0


def test_put_really_uploads_through_put_object(s3):
    # A small file: boto3's transfer manager sends one put_object with our type.
    store, stub = s3
    stub.add_response("put_object", {}, {
        "Bucket": "recordings", "Key": "abc.m4a", "Body": ANY, "ContentType": "audio/mp4",
        "ChecksumAlgorithm": ANY,
    })
    store.put("abc.m4a", io.BytesIO(b"audio"), "audio/mp4")


def test_open_streams_body_with_size_and_type(s3):
    store, stub = s3
    stub.add_response(
        "get_object",
        {"Body": body(b"audio-data"), "ContentLength": 10, "ContentType": "audio/mpeg"},
        {"Bucket": "recordings", "Key": "abc.mp3"},
    )
    got = store.open("abc.mp3")
    assert (got.size, got.content_type) == (10, "audio/mpeg")
    assert got.body.read(5) + got.body.read() == b"audio-data"
    got.body.close()


@pytest.mark.parametrize("code", ["NoSuchKey", "NotFound", "404"])
def test_open_missing_object_is_file_not_found(s3, code):
    store, stub = s3
    stub.add_client_error("get_object", service_error_code=code, http_status_code=404)
    with pytest.raises(FileNotFound):
        store.open("k.m4a")


def test_get_returns_bytes_and_content_type(s3):
    store, stub = s3
    stub.add_response("get_object", {"Body": body(b"audio"), "ContentType": "audio/mpeg"},
                      {"Bucket": "recordings", "Key": "abc.mp3"})
    got = store.get("abc.mp3")
    assert (got.data, got.content_type) == (b"audio", "audio/mpeg")


def test_get_without_content_type_is_octet_stream(s3):
    store, stub = s3
    stub.add_response("get_object", {"Body": body(b"x")}, {"Bucket": "recordings", "Key": "k"})
    assert store.get("k").content_type == "application/octet-stream"


@pytest.mark.parametrize("code", ["NoSuchKey", "NotFound", "404"])
def test_missing_object_is_file_not_found(s3, code):
    store, stub = s3
    stub.add_client_error("get_object", service_error_code=code, http_status_code=404)
    with pytest.raises(FileNotFound):
        store.get("k.m4a")


@pytest.mark.parametrize("code", ["AccessDenied", "NoSuchBucket", "InternalError"])
def test_other_get_errors_pass_through(s3, code):
    store, stub = s3
    stub.add_client_error("get_object", service_error_code=code, http_status_code=500)
    with pytest.raises(ClientError) as e:
        store.get("k.m4a")
    assert not isinstance(e.value, FileNotFound)


def test_delete(s3):
    store, stub = s3
    stub.add_response("delete_object", {}, {"Bucket": "recordings", "Key": "old.mp3"})
    store.delete("old.mp3")


def test_exists_true(s3):
    store, stub = s3
    stub.add_response("head_object", {}, {"Bucket": "recordings", "Key": "k"})
    assert store.exists("k") is True


@pytest.mark.parametrize("code", ["NoSuchKey", "NotFound", "404"])
def test_exists_false_when_missing(s3, code):
    store, stub = s3
    stub.add_client_error("head_object", service_error_code=code, http_status_code=404)
    assert store.exists("k") is False


def test_exists_other_errors_pass_through(s3):
    store, stub = s3
    stub.add_client_error("head_object", service_error_code="AccessDenied", http_status_code=403)
    with pytest.raises(ClientError):
        store.exists("k")


def test_from_env_uses_the_same_s3_vars_and_defaults(monkeypatch):
    for var in ("S3_ENDPOINT_URL", "S3_REGION", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY", "S3_BUCKET"):
        monkeypatch.delenv(var, raising=False)
    store = S3Storage.from_env()
    assert (store.bucket, store._region, store._endpoint_url) == ("recordings", "ap-northeast-1", None)

    monkeypatch.setenv("S3_ENDPOINT_URL", "https://x.supabase.co/storage/v1/s3")
    monkeypatch.setenv("S3_REGION", "eu-west-1")
    monkeypatch.setenv("S3_ACCESS_KEY_ID", "id")
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("S3_BUCKET", "calls")
    store = S3Storage.from_env()
    client = store.client()
    assert store.bucket == "calls"
    assert client.meta.endpoint_url == "https://x.supabase.co/storage/v1/s3"
    assert client.meta.region_name == "eu-west-1"
    assert client.meta.config.signature_version == "s3v4"
    creds = client._request_signer._credentials
    assert (creds.access_key, creds.secret_key) == ("id", "secret")


def test_presigned_url_is_a_signed_get_for_the_key():
    # The client S3Storage builds itself (SigV4), as in production. Signing is offline.
    store = S3Storage(
        bucket="recordings", endpoint_url="https://proj.supabase.co/storage/v1/s3",
        region="ap-northeast-1", access_key_id="test", secret_access_key="test",
    )
    url = store.presigned_url("abc.m4a", 300)
    assert url.startswith("https://proj.supabase.co/storage/v1/s3/recordings/abc.m4a?")
    assert "X-Amz-Expires=300" in url
    assert "X-Amz-Signature=" in url
