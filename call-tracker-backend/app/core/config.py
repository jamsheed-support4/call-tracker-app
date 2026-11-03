from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()


class _AuthSettings(BaseSettings):
    secret_key: Optional[str] = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
