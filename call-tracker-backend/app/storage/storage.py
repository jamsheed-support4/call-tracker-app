import os
import boto3
from botocore.config import Config

# S3-compatible storage (Supabase now, R2/S3 later — same code, just change these env values)
S3_ENDPOINT   = os.getenv("S3_ENDPOINT_URL")
S3_REGION     = os.getenv("S3_REGION", "ap-northeast-1")
S3_ACCESS_KEY = os.getenv("S3_ACCESS_KEY_ID")
S3_SECRET_KEY = os.getenv("S3_SECRET_ACCESS_KEY")
S3_BUCKET     = os.getenv("S3_BUCKET", "recordings")

_client = None

def _client_():
    global _client
    if _client is None:
        _client = boto3.client(
            "s3",
            endpoint_url=S3_ENDPOINT,
            aws_access_key_id=S3_ACCESS_KEY,
            aws_secret_access_key=S3_SECRET_KEY,
            region_name=S3_REGION,
            config=Config(signature_version="s3v4"),
        )
    return _client

def upload_file(key: str, data: bytes, content_type: str = "audio/mp4"):
    _client_().put_object(Bucket=S3_BUCKET, Key=key, Body=data, ContentType=content_type)

def download_file(key: str) -> bytes:
    obj = _client_().get_object(Bucket=S3_BUCKET, Key=key)
    return obj["Body"].read()