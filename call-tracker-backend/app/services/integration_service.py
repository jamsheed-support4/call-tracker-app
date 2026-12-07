"""The read-only CRM integration API (/integrations/*): agents, calls filtered
by agent / customer phone / date / type, and short-lived recording links.

Takes a DB session and plain values, never FastAPI types. Failures are raised
as app.services.errors exceptions; the /integrations routes map them to HTTP.

Which calls and agents appear follows the dashboard: every call (disabled
agents' and old devices' too), every role="agent" user.
"""
import hashlib
import hmac
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional, Sequence

from jose import JWTError, jwt
from sqlalchemy import and_, exists, false, func, select
from sqlalchemy.orm import Session, joinedload

from app import models
from app.core import config
from app.core.constants import CHANNELS, IST
from app.core.employee_code import normalize_employee_code
from app.core.phone import normalize_phone
from app.services import recording_service
from app.services.call_service import call_order
from app.services.errors import NotFound, Unauthorized, Unavailable, ValidationFailed
from app.services.validation import canonical_uuid

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
# Most values one comma-separated filter (agent_ids, phones) may hold.
MAX_FILTER_VALUES = 200
# The call types the API filters on (calls.direction, trimmed, any case).
# 'unknown': WhatsApp calls known only from their Cube recording.
CALL_TYPES = ("incoming", "outgoing", "missed", "rejected", "unknown")
# How long a recording link works, in seconds.
RECORDING_URL_TTL = 300

CALL_NOT_FOUND = "Call not found"
NO_RECORDING = recording_service.NO_RECORDING
INTEGRATIONS_DISABLED = "Integration API is not enabled"
BAD_LINK = "Invalid or expired recording link"

# Our own signed recording links (for storage that can't presign).
_LINK_AUDIENCE = "integration-recording"
_LINK_ALGORITHM = "HS256"
_LINK_LABEL = b"dialync-recording-link-v1"


# ---------- agents ----------

def parse_employee_code(value: Optional[str]) -> Optional[str]:
    """An employee code as stored (trimmed, upper case), by the one rule in
    app.core.employee_code. None = no filter; a blank or malformed code is
    ValidationFailed."""
    try:
        return normalize_employee_code(value)
    except ValueError as e:
        raise ValidationFailed(str(e)) from None


def list_agents(db: Session, employee_code: Optional[str] = None) -> list[models.User]:
    """Every agent (admins excluded, disabled ones included), ordered by name:
    the same set /admin/agents lists. With employee_code, only the agent with
    that code, in any case (at most one: codes are unique)."""
    code = parse_employee_code(employee_code)
    query = db.query(models.User).filter(models.User.role == "agent")
    if code is not None:
        # The same case-insensitive comparison agent_service's duplicate check uses.
        query = query.filter(func.upper(models.User.workpulse_employee_id) == code)
    return query.order_by(models.User.name, models.User.id).all()


# ---------- filters ----------

def _split(value: str, name: str) -> list[str]:
    items = [v.strip() for v in value.split(",")]
    items = [v for v in items if v]
    if len(items) > MAX_FILTER_VALUES:
        raise ValidationFailed(f"{name} may hold at most {MAX_FILTER_VALUES} values")
    return items


def parse_agent_ids(value: Optional[str]) -> Optional[list[str]]:
    """'id1,id2' -> canonical UUIDs (a malformed one is ValidationFailed).
    None = no filter; '' gives [] (matches nothing)."""
    if value is None:
        return None
    return list(dict.fromkeys(canonical_uuid(v, "agent_ids") for v in _split(value, "agent_ids")))


def parse_phones(value: Optional[str]) -> Optional[list[str]]:
    """'09995817432,+91 98...' -> E.164 numbers; invalid ones are dropped.
    None = no filter; '' or only invalid numbers gives [] (matches nothing)."""
    if value is None:
        return None
    normalised = (normalize_phone(v) for v in _split(value, "phones"))
    return list(dict.fromkeys(n for n in normalised if n))


def ist_day_start(day: date) -> datetime:
    """Midnight at the start of `day`, India time."""
    return datetime.combine(day, time.min, tzinfo=IST)


@dataclass(frozen=True)
class CallQuery:
    """Which calls to include. None means "don't filter on this"; an empty
    agent_ids or phones means "match nothing" (never "everything")."""
    agent_ids: Optional[Sequence[str]] = None  # canonical UUIDs
    phones: Optional[Sequence[str]] = None     # E.164, as in calls.phone_normalized
    date_from: Optional[date] = None           # inclusive, India date
    date_to: Optional[date] = None             # inclusive, India date
    call_type: Optional[str] = None            # one of CALL_TYPES
    channel: Optional[str] = None              # one of CHANNELS; None = both

    def __post_init__(self):
        if self.call_type is not None and self.call_type not in CALL_TYPES:
            raise ValidationFailed(f"call_type must be one of: {', '.join(CALL_TYPES)}")
        if self.channel is not None and self.channel not in CHANNELS:
            raise ValidationFailed(f"channel must be one of: {', '.join(CHANNELS)}")
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValidationFailed("date_from must not be after date_to")

    @classmethod
    def from_params(
        cls,
        agent_ids: Optional[str] = None,
        phones: Optional[str] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        call_type: Optional[str] = None,
        channel: Optional[str] = None,
    ) -> "CallQuery":
        """From the API's raw query values (comma-separated lists)."""
        return cls(parse_agent_ids(agent_ids), parse_phones(phones), date_from, date_to, call_type, channel)

    def conditions(self) -> list:
        conds = []
        if self.agent_ids is not None:
            conds.append(models.Call.user_id.in_(self.agent_ids) if self.agent_ids else false())
        if self.phones is not None:
            conds.append(models.Call.phone_normalized.in_(self.phones) if self.phones else false())
        if self.date_from:
            conds.append(models.Call.started_at >= ist_day_start(self.date_from))
        if self.date_to:
            # Up to the end of that day: before the next India midnight.
            conds.append(models.Call.started_at < ist_day_start(self.date_to + timedelta(days=1)))
        if self.call_type:
            conds.append(func.lower(func.trim(models.Call.direction)) == self.call_type)
        if self.channel:
            conds.append(models.Call.channel == self.channel)
        return conds


# ---------- calls ----------

def has_recording_sql():
    """True when the call has playable audio: what the dashboard shows a player
    for (status "uploaded") and a stored recording row to play."""
    return and_(
        models.Call.recording_status == "uploaded",
        exists().where(models.Recording.call_id == models.Call.id),
    )


@dataclass
class IntegrationCall:
    call: models.Call  # .user loaded
    has_recording: bool


def _calls_query(db: Session):
    return (
        db.query(models.Call, has_recording_sql().label("has_recording"))
        .options(joinedload(models.Call.user))
    )


def list_calls(
    db: Session, query: CallQuery, page: int = 1, page_size: int = DEFAULT_PAGE_SIZE,
) -> tuple[list[IntegrationCall], int]:
    """One page of matching calls, newest first, and the number of matching
    calls ignoring paging."""
    if page < 1:
        raise ValidationFailed("page must be at least 1")
    if not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValidationFailed(f"page_size must be between 1 and {MAX_PAGE_SIZE}")
    conds = query.conditions()
    total = db.scalar(select(func.count(models.Call.id)).where(*conds))
    rows = (
        _calls_query(db)
        .filter(*conds)
        .order_by(*call_order())
        .limit(page_size)
        .offset((page - 1) * page_size)
        .all()
    )
    return [IntegrationCall(c, bool(h)) for c, h in rows], total


def get_call(db: Session, call_id: str) -> IntegrationCall:
    """Raises ValidationFailed (malformed id) or NotFound(CALL_NOT_FOUND)."""
    call_id = canonical_uuid(call_id, "call_id")
    row = _calls_query(db).filter(models.Call.id == call_id).first()
    if row is None:
        raise NotFound(CALL_NOT_FOUND)
    return IntegrationCall(row[0], bool(row[1]))


# ---------- recording links ----------

@dataclass
class IntegrationRecordingLink:
    call_id: str        # canonical
    url: Optional[str]  # presigned storage URL, or None (see recording_link)
    content_type: str


def recording_link(db: Session, call_id: str) -> IntegrationRecordingLink:
    """A link to the call's audio, valid RECORDING_URL_TTL seconds. url is None
    when storage can't presign: then hand out recording_token() instead.

    NotFound(CALL_NOT_FOUND) for an unknown call, NotFound(NO_RECORDING) when it
    has no playable recording, NotFound(FILE_MISSING) / Unavailable from storage.
    """
    found = get_call(db, call_id)
    if not found.has_recording:
        raise NotFound(NO_RECORDING)
    link = recording_service.recording_link(db, found.call.id, RECORDING_URL_TTL)
    return IntegrationRecordingLink(call_id=found.call.id, url=link.url, content_type=link.content_type)


def _link_secret(client: str = config.INTEGRATION_CRM) -> str:
    """The signing key for recording links issued to `client`: derived from
    that client's API key (never SECRET_KEY, so a link can't pass as a login
    token and vice versa). Rotating a client's key kills every link issued to
    it, and only those. Unavailable when the client has no key."""
    api_key = config.integration_settings.client_keys().get(client)
    if api_key is None:
        raise Unavailable(INTEGRATIONS_DISABLED)
    # The CRM keeps the original label, so its links are unchanged.
    label = _LINK_LABEL if client == config.INTEGRATION_CRM else _LINK_LABEL + b":" + client.encode("utf-8")
    return hmac.new(api_key.encode("utf-8"), label, hashlib.sha256).hexdigest()


def recording_token(call_id: str, now: Optional[datetime] = None,
                    client: str = config.INTEGRATION_CRM) -> str:
    """A token that lets its holder stream this one call's audio for
    RECORDING_URL_TTL seconds, signed for `client`. The CRM's tokens are as
    they always were; another client's carry its name in the kid header.
    `now` is for tests."""
    issued = now or datetime.now(timezone.utc)
    claims = {
        "sub": canonical_uuid(call_id, "call_id"),
        "aud": _LINK_AUDIENCE,
        "exp": issued + timedelta(seconds=RECORDING_URL_TTL),
    }
    headers = None if client == config.INTEGRATION_CRM else {"kid": client}
    return jwt.encode(claims, _link_secret(client), algorithm=_LINK_ALGORITHM, headers=headers)


def _link_client(token: str) -> str:
    """The client a link was issued to: its kid header, none = the CRM. Read
    before the signature is checked, so it only picks the key to check with."""
    try:
        kid = jwt.get_unverified_header(token).get("kid", config.INTEGRATION_CRM)
    except JWTError:
        raise Unauthorized(BAD_LINK) from None
    if not isinstance(kid, str):
        raise Unauthorized(BAD_LINK)
    return kid


def check_recording_token(call_id: str, token: Optional[str]) -> str:
    """The canonical call id if `token` is a valid, unexpired link for it,
    issued to a client that still has its key and recording access. Raises
    Unauthorized(BAD_LINK), or Unavailable when the API is disabled."""
    settings = config.integration_settings
    if not settings.client_keys():
        raise Unavailable(INTEGRATIONS_DISABLED)
    call_id = canonical_uuid(call_id, "call_id")
    if not token:
        raise Unauthorized(BAD_LINK)
    client = _link_client(token)
    if client not in settings.client_keys() or config.SCOPE_RECORDINGS not in settings.scopes(client):
        raise Unauthorized(BAD_LINK)
    try:
        claims = jwt.decode(token, _link_secret(client), algorithms=[_LINK_ALGORITHM],
                            audience=_LINK_AUDIENCE, options={"require_exp": True, "require_sub": True})
    except JWTError:
        raise Unauthorized(BAD_LINK) from None
    if claims.get("sub") != call_id:
        raise Unauthorized(BAD_LINK)
    return call_id
