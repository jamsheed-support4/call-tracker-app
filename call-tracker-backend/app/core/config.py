import json
from datetime import time
from functools import lru_cache
from typing import Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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
    # Store the audio of Cube-only WhatsApp calls (a Cube file with no
    # WhatsApp notification: no confirmed call, so it may be room audio).
    # Off = withheld (recording_status "withheld"), nothing stored.
    store_unconfirmed_whatsapp_audio: bool = False

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

upload_settings = UploadSettings()


# Integration API clients (one key each) and the scopes the /integrations/*
# routes require (app/api/deps.py: require_integration_scope).
INTEGRATION_CRM = "crm"
INTEGRATION_WORKPULSE = "workpulse"
SCOPE_AGENTS = "agents"          # GET /integrations/agents
SCOPE_CALLS = "calls"            # GET /integrations/calls and /integrations/calls/{id}
SCOPE_RECORDINGS = "recordings"  # GET /integrations/calls/{id}/recording-url, and its links


class IntegrationSettings(BaseSettings):
    """The read-only integration API (/integrations/*). One key per client, so
    each can be rotated or revoked on its own: INTEGRATION_API_KEY (the CRM) and
    WORKPULSE_INTEGRATION_API_KEY (WorkPulse). Unset or blank = that key opens
    nothing; both unset = the API is switched off (503), never open."""
    integration_api_key: Optional[SecretStr] = None
    workpulse_integration_api_key: Optional[SecretStr] = None
    # WorkPulse's key reads agents and calls; recording links only when this is true.
    workpulse_recording_access: bool = False

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    def api_key(self) -> Optional[str]:
        """The CRM's key, or None when unset."""
        if self.integration_api_key is None:
            return None
        return self.integration_api_key.get_secret_value().strip() or None

    def workpulse_api_key(self) -> Optional[str]:
        """WorkPulse's key, or None when unset."""
        if self.workpulse_integration_api_key is None:
            return None
        return self.workpulse_integration_api_key.get_secret_value().strip() or None

    def client_keys(self) -> dict[str, str]:
        """{client: key} for every configured key. Empty = the integration API is off."""
        keys = {INTEGRATION_CRM: self.api_key(), INTEGRATION_WORKPULSE: self.workpulse_api_key()}
        return {client: key for client, key in keys.items() if key is not None}

    def scopes(self, client: str) -> frozenset[str]:
        """What a client may read. The CRM: everything, as before WorkPulse had a
        key. WorkPulse: agents and calls, plus recordings only with
        WORKPULSE_RECORDING_ACCESS. Anyone else: nothing."""
        if client == INTEGRATION_CRM:
            return frozenset({SCOPE_AGENTS, SCOPE_CALLS, SCOPE_RECORDINGS})
        if client == INTEGRATION_WORKPULSE:
            granted = {SCOPE_AGENTS, SCOPE_CALLS}
            if self.workpulse_recording_access:
                granted.add(SCOPE_RECORDINGS)
            return frozenset(granted)
        return frozenset()

integration_settings = IntegrationSettings()


# ---------------------------------------------------------------------------
# Office hours, agent status and alerts (see app/core/office_hours.py)
# ---------------------------------------------------------------------------
DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")  # index = date.weekday()
DEFAULT_OFFICE_HOURS = (
    '{"mon":"09:45-18:00","tue":"09:45-18:00","wed":"09:45-18:00","thu":"09:45-18:00",'
    '"fri":"09:45-18:00","sat":"09:45-15:30","sun":null}'
)


def _parse_hhmm(value: str) -> time:
    hh, sep, mm = value.strip().partition(":")
    if not sep or len(hh) != 2 or len(mm) != 2 or not (hh + mm).isdigit():
        raise ValueError(f"{value!r} is not HH:MM")
    try:
        return time(int(hh), int(mm))
    except ValueError as e:  # 24:00, 09:60 ...
        raise ValueError(f"{value!r} is not a valid HH:MM time") from e


@lru_cache(maxsize=16)  # parsed on every office-hours lookup; the result is never mutated
def parse_office_hours(raw: str) -> dict[str, Optional[tuple[time, time]]]:
    """OFFICE_HOURS JSON -> {day: (start, end) or None}. Every day key must be
    present (null = off), start < end, both HH:MM. Raises ValueError."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"OFFICE_HOURS is not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ValueError("OFFICE_HOURS must be a JSON object keyed by day (mon..sun)")
    unknown = set(data) - set(DAY_KEYS)
    missing = set(DAY_KEYS) - set(data)
    if unknown or missing:
        raise ValueError(
            f"OFFICE_HOURS needs exactly the keys {', '.join(DAY_KEYS)} "
            f"(unknown: {sorted(unknown) or '-'}, missing: {sorted(missing) or '-'})")
    hours: dict[str, Optional[tuple[time, time]]] = {}
    for day in DAY_KEYS:
        value = data[day]
        if value is None:
            hours[day] = None
            continue
        if not isinstance(value, str) or "-" not in value:
            raise ValueError(f"OFFICE_HOURS[{day!r}] must be \"HH:MM-HH:MM\" or null, got {value!r}")
        start_s, _, end_s = value.partition("-")
        start, end = _parse_hhmm(start_s), _parse_hhmm(end_s)
        if start >= end:
            raise ValueError(f"OFFICE_HOURS[{day!r}]: start {start_s} must be before end {end_s}")
        hours[day] = (start, end)
    return hours


class OfficeSettings(BaseSettings):
    """Office hours drive the agent status label, offline counts and alerts,
    never whether sync is accepted (that is 24/7). Built at import, so a bad
    value stops the app at startup."""
    office_hours: str = DEFAULT_OFFICE_HOURS
    timezone: str = "Asia/Kolkata"
    # Seen less than this long ago = Online; exactly this long = Offline.
    offline_after_minutes: PositiveInt = 30
    # The in-process 30-minute status check (off e.g. on staging). The manual
    # /internal/jobs/status-check endpoint works either way.
    status_check_enabled: bool = True
    # Header X-Internal-Job-Token for /internal/jobs/*. Unset = endpoint off (503).
    internal_job_token: Optional[SecretStr] = None
    alert_long_offline_minutes: PositiveInt = 120
    alert_frequent_offline_count: PositiveInt = 3
    # An agent this long after creation with no sync gets a never_synced alert.
    alert_never_synced_hours: PositiveInt = 24
    # Status-check rows older than this are deleted (daily, at end of office day).
    status_check_retention_days: PositiveInt = 90
    # Newest Android app version ("1.4.0"). Unset = no app_outdated issue.
    latest_app_version: Optional[str] = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("office_hours")
    @classmethod
    def _valid_office_hours(cls, v: str) -> str:
        parse_office_hours(v)
        return v

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ValueError(f"TIMEZONE {v!r} is not a known IANA time zone") from e
        return v

    @field_validator("latest_app_version")
    @classmethod
    def _valid_latest_version(cls, v: Optional[str]) -> Optional[str]:
        v = (v or "").strip() or None
        if v is not None and parse_version(v) is None:
            raise ValueError(f"LATEST_APP_VERSION {v!r} must look like 1.4 or 1.4.0")
        return v

    @property
    def hours(self) -> dict[str, Optional[tuple[time, time]]]:
        return parse_office_hours(self.office_hours)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def job_token(self) -> Optional[str]:
        if self.internal_job_token is None:
            return None
        return self.internal_job_token.get_secret_value().strip() or None


def parse_version(v: Optional[str]) -> Optional[tuple[int, ...]]:
    """'1.3.1' -> (1, 3, 1); anything else (None, '1.3-beta', 'seed') -> None."""
    parts = (v or "").strip().split(".")
    if not parts or not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


office_settings = OfficeSettings()
