from typing import Literal, Optional

from pydantic import PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()


class _AuthSettings(BaseSettings):
    secret_key: Optional[str] = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


class StorageSettings(BaseSettings):
    """Where recordings live. Unset = S3 (production), configured by the S3_*
    env vars read in app/storage/s3.py."""
    storage_backend: Literal["s3", "local"] = "s3"
    # Only for "local": the directory files go in (default: <backend>/recordings).
    local_storage_dir: Optional[str] = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

# Built at import, so a bad STORAGE_BACKEND stops the app at startup.
storage_settings = StorageSettings()


class UploadSettings(BaseSettings):
    """Limits on what the phone may upload."""
    # Largest recording accepted, in bytes, checked on the upload and again on
    # the converted file. 50,000,000 stays under Supabase's 50 MB per-file limit.
    max_upload_bytes: PositiveInt = 50_000_000

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

upload_settings = UploadSettings()
