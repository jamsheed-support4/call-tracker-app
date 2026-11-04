"""S3-compatible storage (Supabase now, R2/S3 later — same code, just change
the S3_* env values). Keys are used as-is as object keys in the bucket."""
import os
from typing import BinaryIO, Optional

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.storage.base import FileNotFound, StorageBackend, StoredFile

# Error codes S3-compatible services use for a missing object.
_NOT_FOUND_CODES = {"NoSuchKey", "NotFound", "404"}


def _is_not_found(e: ClientError) -> bool:
    return e.response.get("Error", {}).get("Code") in _NOT_FOUND_CODES


class S3Storage(StorageBackend):
    def __init__(
        self,
        bucket: str,
        endpoint_url: Optional[str] = None,
        region: Optional[str] = None,
        access_key_id: Optional[str] = None,
        secret_access_key: Optional[str] = None,
        client=None,  # a ready boto3 client, for tests
    ):
        self.bucket = bucket
        self._endpoint_url = endpoint_url
        self._region = region
        self._access_key_id = access_key_id
        self._secret_access_key = secret_access_key
        self._client = client

    @classmethod
    def from_env(cls) -> "S3Storage":
        """Configured from the S3_* env vars, with the same defaults as always."""
        return cls(
            bucket=os.getenv("S3_BUCKET", "recordings"),
            endpoint_url=os.getenv("S3_ENDPOINT_URL"),
            region=os.getenv("S3_REGION", "ap-northeast-1"),
            access_key_id=os.getenv("S3_ACCESS_KEY_ID"),
            secret_access_key=os.getenv("S3_SECRET_ACCESS_KEY"),
        )

    def client(self):
        if self._client is None:
            self._client = boto3.client(
                "s3",
                endpoint_url=self._endpoint_url,
                aws_access_key_id=self._access_key_id,
                aws_secret_access_key=self._secret_access_key,
                region_name=self._region,
                config=Config(signature_version="s3v4"),
            )
        return self._client

    def put(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        self.client().put_object(
            Bucket=self.bucket, Key=key, Body=fileobj.read(), ContentType=content_type,
        )

    def get(self, key: str) -> StoredFile:
        try:
            obj = self.client().get_object(Bucket=self.bucket, Key=key)
        except ClientError as e:
            if _is_not_found(e):
                raise FileNotFound(key) from e
            raise
        return StoredFile(
            data=obj["Body"].read(),
            content_type=obj.get("ContentType") or "application/octet-stream",
        )

    def delete(self, key: str) -> None:
        # S3 reports success for a key that doesn't exist.
        self.client().delete_object(Bucket=self.bucket, Key=key)

    def exists(self, key: str) -> bool:
        try:
            self.client().head_object(Bucket=self.bucket, Key=key)
        except ClientError as e:
            if _is_not_found(e):
                return False
            raise
        return True
