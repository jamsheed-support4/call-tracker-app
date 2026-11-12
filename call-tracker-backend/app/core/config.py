from typing import Literal, Optional

from pydantic import PositiveInt, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The only Postgres driver we install. SQLAlchemy 2.1 maps a bare
# "postgresql://" to psycopg (v3), which isn't installed, so name it explicitly.
POSTGRES_DRIVER_SCHEME = "postgresql+psycopg2"


def normalize_database_url(url: str) -> str:
    """postgres:// and postgresql:// (no driver) -> postgresql+psycopg2://.

    URLs that already name a driver (postgresql+xxx://) and non-Postgres URLs
    are returned unchanged. Only the scheme is touched, so credentials, host
    and query string stay byte-for-byte the same.
    """
    scheme, sep, rest = url.partition("://")
    if sep and scheme.lower() in ("postgres", "postgresql"):
        return f"{POSTGRES_DRIVER_SCHEME}://{rest}"
    return url


class Settings(BaseSettings):
    database_url: str

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, v: str) -> str:
        return normalize_database_url(v)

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


class IntegrationSettings(BaseSettings):
    """The read-only CRM integration API (/integrations/*). Unset or blank
    INTEGRATION_API_KEY = the API is switched off (503), never open."""
    integration_api_key: Optional[SecretStr] = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    def api_key(self) -> Optional[str]:
        """The configured key, or None when the integration API is off."""
        if self.integration_api_key is None:
            return None
        return self.integration_api_key.get_secret_value().strip() or None

integration_settings = IntegrationSettings()
