import csv
import io
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, joinedload

from database import get_db, engine, Base, SessionLocal
from fastapi.middleware.cors import CORSMiddleware
import models
from fastapi.security import OAuth2PasswordRequestForm
from auth import verify_password, create_token, get_current_user, require_admin,hash_password
import os
from fastapi import UploadFile, File, Form
from fastapi.responses import FileResponse, Response, StreamingResponse
import storage
import audio_convert
import login_throttle
import connect_code
import missed_callbacks


Base.metadata.create_all(bind=engine)  # safety: ensure tables exist


def _migrate_connect_codes() -> None:
    """Bring an existing database up to the connect-code schema, idempotently.

    create_all() only creates missing TABLES, so a live users table needs the new
    column added by hand. Every statement is IF-NOT-EXISTS/no-op safe, so this is
    harmless on a fresh database and on every subsequent boot.
    """
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS connect_code VARCHAR")
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_connect_code ON users (connect_code)"
        )
        # Agents onboarded by code have no password at all.
        conn.exec_driver_sql("ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL")

    # Backfill: no existing agent may be left without a code.
    db = SessionLocal()
    try:
        pending = (
            db.query(models.User)
            .filter(models.User.role == "agent", models.User.connect_code.is_(None))
            .all()
        )
        for agent in pending:
            agent.connect_code = connect_code.unique_code(db)
            db.flush()  # claim the code now, so the next loop sees it as taken
        if pending:
            db.commit()
    finally:
        db.close()


def _migrate_device_binding() -> None:
    """Add the device-binding columns to an existing database, idempotently.

    Same reasoning as _migrate_connect_codes: create_all() never alters a table
    that already exists. Nothing is backfilled on purpose — a NULL
    current_device_id / session_token simply means "not device-bound yet", and
    every token issued before this change carries no device claims, so those
    sessions keep working until the phone re-pairs.
    """
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS current_device_id UUID"
        )
        conn.exec_driver_sql(
            "ALTER TABLE devices ADD COLUMN IF NOT EXISTS session_token VARCHAR"
        )


# Call types that never have a conversation, so never a recording. Some phones
# log ring time as the duration of a missed call; it must not count as talk time.
NO_RECORDING_DIRECTIONS = ("missed", "rejected", "blocked")
# Only these can be "answered" (and so expected to have a recording).
ANSWERED_DIRECTIONS = ("incoming", "outgoing")


def is_no_recording_direction(direction: Optional[str]) -> bool:
    return (direction or "").strip().lower() in NO_RECORDING_DIRECTIONS


def _migrate_unanswered_calls() -> None:
    """Fix rows synced before missed/rejected/blocked calls were normalised.

    Sets their duration to 0 and marks them "not_needed", exactly as /calls/batch
    now does on insert. A recording already uploaded for one is left alone (its
    status stays "uploaded") so no audio becomes unreachable. Only touches rows
    that still need fixing, so it's a no-op on every boot after the first.
    """
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            UPDATE calls
            SET duration_sec = 0,
                recording_status = CASE
                    WHEN recording_status = 'uploaded' THEN 'uploaded'
                    ELSE 'not_needed'
                END
            WHERE lower(trim(direction)) IN ('missed', 'rejected', 'blocked')
              AND (
                  duration_sec IS DISTINCT FROM 0
                  OR recording_status IS DISTINCT FROM 'not_needed'
                     AND recording_status IS DISTINCT FROM 'uploaded'
              )
            """
        )


# Device binding first: it is pure DDL, and _migrate_connect_codes' backfill runs
# ORM queries that select every User column — including current_device_id.
_migrate_device_binding()
_migrate_connect_codes()
_migrate_unanswered_calls()

app = FastAPI(title="Dialync API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "https://call-tracker-app-pi.vercel.app",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Shortest password accepted anywhere passwords are set (admin change-password,
# agent create/edit).
MIN_PASSWORD_LENGTH = 8

# Local folder where recordings are stored (created if missing).
RECORDINGS_DIR = os.path.join(os.path.dirname(__file__), "recordings")
os.makedirs(RECORDINGS_DIR, exist_ok=True)

# ---------- what the app sends us ----------

class CallIn(BaseModel):
    client_call_id: str
    phone_number: Optional[str] = None
    contact_name: Optional[str] = None
    direction: str
    started_at: datetime
    duration_sec: int = 0


class BatchIn(BaseModel):
    device_id: str
    user_id: str
    calls: list[CallIn]


# ---------- what we send back ----------

class CallOut(BaseModel):
    id: str
    phone_number: Optional[str]
    contact_name: Optional[str]
    direction: str
    started_at: Optional[datetime]
    duration_sec: int
    recording_status: str
    agent_name: Optional[str] = None

    class Config:
        from_attributes = True


class AgentIn(BaseModel):
    name: str
    email: str
    password: Optional[str] = None    # omitted = no password; agent pairs by connect code


class AgentUpdate(BaseModel):
    name: str
    email: str
    password: Optional[str] = None    # blank/missing = keep current password
    is_active: Optional[bool] = None  # missing = keep current status


class AgentOut(BaseModel):
    id: str
    name: str
    email: str
    role: str
    is_active: bool
    call_count: int = 0
    connect_code: Optional[str] = None

    class Config:
        from_attributes = True


@app.get("/")
def health():
    return {"status": "ok", "service": "call-tracker"}

@app.post("/auth/login")
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    # Throttle gate: too many recent failures from this IP -> 429 before any lookup.
    ip = login_throttle.client_ip(request)
    wait = login_throttle.retry_after(ip)
    if wait:
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Please try again in a few minutes.",
            headers={"Retry-After": str(wait)},
        )
    user = db.query(models.User).filter(models.User.email == form.username.lower()).first()
    # password_hash is NULL for agents onboarded by connect code — such an account
    # can never be logged into with a password, so fail it like a wrong password.
    if not user or not user.password_hash or not verify_password(form.password, user.password_hash):
        login_throttle.record_failure(ip)
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account disabled")
    # Agents (phone app) get a non-expiring token so background sync never stops;
    # disabling the agent (is_active=False) revokes it. Admins keep the 12h expiry.
    if user.role == "agent":
        token = create_token(user_id=user.id, role=user.role, expires_in=None)
    else:
        token = create_token(user_id=user.id, role=user.role)
    login_throttle.reset(ip)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user.id, "name": user.name, "email": user.email, "role": user.role},
    }

class DeviceIn(BaseModel):
    brand: Optional[str] = None
    model: Optional[str] = None
    android_version: Optional[str] = None
    tracked_sim_id: Optional[str] = None


def upsert_device(
    db: Session,
    user: models.User,
    device: DeviceIn,
    new_session: bool = False,
) -> models.Device:
    """One device per user: reuse the existing row if there is one, else create it.

    Whichever row the user ends up on is recorded as their current device. With
    new_session=True (a fresh pairing) the row also gets a brand-new session
    token, which is what invalidates any token bound to the previous pairing.
    """
    existing = db.query(models.Device).filter(models.Device.user_id == user.id).first()
    if existing:
        existing.brand = device.brand or existing.brand
        existing.model = device.model or existing.model
        existing.android_version = device.android_version or existing.android_version
        existing.tracked_sim_id = device.tracked_sim_id or existing.tracked_sim_id
        if new_session:
            existing.session_token = secrets.token_urlsafe(16)
        user.current_device_id = existing.id
        db.commit()
        return existing

    new_device = models.Device(
        user_id=user.id,
        brand=device.brand,
        model=device.model,
        android_version=device.android_version,
        tracked_sim_id=device.tracked_sim_id,
        session_token=secrets.token_urlsafe(16) if new_session else None,
    )
    db.add(new_device)
    db.flush()
    user.current_device_id = new_device.id
    db.commit()
    db.refresh(new_device)
    return new_device


@app.post("/devices/register")
def register_device(
    device: DeviceIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return {"device_id": upsert_device(db, user, device).id}


class ConnectIn(BaseModel):
    connect_code: str
    device: Optional[DeviceIn] = None


@app.post("/devices/connect")
def connect_device(
    data: ConnectIn,
    request: Request,
    db: Session = Depends(get_db),
):
    """Pair a phone using the agent's connect code — no email or password needed.

    Public, like /auth/login: the code IS the credential, so this is rate-limited
    per IP and every failure returns the same generic error (an unknown code and a
    disabled agent must be indistinguishable, or the endpoint would confirm which
    codes exist).
    """
    ip = login_throttle.client_ip(request)
    wait = login_throttle.retry_after(ip)
    if wait:
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Please try again in a few minutes.",
            headers={"Retry-After": str(wait)},
        )

    invalid = HTTPException(status_code=401, detail="Invalid or inactive connect code")

    code = connect_code.canonical(data.connect_code)
    agent = (
        db.query(models.User)
        .filter(
            models.User.connect_code == code,
            models.User.role == "agent",
        )
        .first()
    )
    if not agent or not agent.is_active:
        login_throttle.record_failure(ip)
        raise invalid

    # new_session=True: this phone becomes the agent's current device and gets a
    # fresh pairing session, so a previously paired phone's token stops validating.
    device = upsert_device(db, agent, data.device or DeviceIn(), new_session=True)

    # As before: non-expiring and revoked by setting is_active=False — now also
    # bound to this pairing, so only this phone can use it.
    token = create_token(
        user_id=agent.id,
        role=agent.role,
        expires_in=None,
        device_id=device.id,
        device_session=device.session_token,
    )
    login_throttle.reset(ip)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": agent.id, "name": agent.name, "email": agent.email, "role": agent.role},
        "device_id": device.id,
    }


@app.post("/admin/agents", response_model=AgentOut)
def create_agent(
    agent: AgentIn,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    # A password is optional now: agents pair their phone with a connect code.
    # One supplied anyway still has to meet the minimum length.
    if agent.password and len(agent.password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters",
        )

    # Don't allow duplicate emails.
    existing = db.query(models.User).filter(models.User.email == agent.email.lower()).first()
    if existing:
        raise HTTPException(status_code=400, detail="A user with this email already exists")

    new_agent = models.User(
        name=agent.name,
        email=agent.email.lower(),
        password_hash=hash_password(agent.password) if agent.password else None,
        role="agent",
        is_active=True,
        connect_code=connect_code.unique_code(db),
    )
    db.add(new_agent)
    db.commit()
    db.refresh(new_agent)
    return new_agent


@app.get("/admin/agents", response_model=list[AgentOut])
def list_agents(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    # One grouped count over calls, outer-joined so agents with 0 calls still appear.
    counts = (
        db.query(models.Call.user_id, func.count(models.Call.id).label("call_count"))
        .group_by(models.Call.user_id)
        .subquery()
    )
    rows = (
        db.query(models.User, func.coalesce(counts.c.call_count, 0))
        .outerjoin(counts, counts.c.user_id == models.User.id)
        .filter(models.User.role == "agent")
        .order_by(models.User.name)
        .all()
    )
    return [
        AgentOut.model_validate(u).model_copy(update={"call_count": n})
        for u, n in rows
    ]


def get_agent_or_404(db: Session, agent_id: uuid.UUID) -> models.User:
    # Only role='agent' users can be managed here — admins can't be edited/deleted.
    agent = (
        db.query(models.User)
        .filter(models.User.id == str(agent_id), models.User.role == "agent")
        .first()
    )
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@app.put("/admin/agents/{agent_id}", response_model=AgentOut)
def update_agent(
    agent_id: uuid.UUID,
    data: AgentUpdate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    agent = get_agent_or_404(db, agent_id)

    # Blank/omitted password means "leave it unchanged"; only a new one is checked.
    if data.password and len(data.password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters",
        )

    # The new email must not belong to a DIFFERENT user.
    email = data.email.lower()
    clash = (
        db.query(models.User)
        .filter(models.User.email == email, models.User.id != agent.id)
        .first()
    )
    if clash:
        raise HTTPException(status_code=400, detail="A user with this email already exists")

    agent.name = data.name
    agent.email = email
    if data.password:
        agent.password_hash = hash_password(data.password)
    if data.is_active is not None:
        agent.is_active = data.is_active
    db.commit()
    db.refresh(agent)

    call_count = db.query(func.count(models.Call.id)).filter(models.Call.user_id == agent.id).scalar()
    return AgentOut.model_validate(agent).model_copy(update={"call_count": call_count})


@app.post("/admin/agents/{agent_id}/regenerate-code", response_model=AgentOut)
def regenerate_connect_code(
    agent_id: uuid.UUID,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    """Issue a fresh connect code, invalidating the old one.

    Use when a code leaks or a phone is lost. Already-issued tokens are NOT
    affected — disable the agent for that (is_active=False).
    """
    agent = get_agent_or_404(db, agent_id)
    agent.connect_code = connect_code.unique_code(db)
    db.commit()
    db.refresh(agent)

    call_count = db.query(func.count(models.Call.id)).filter(models.Call.user_id == agent.id).scalar()
    return AgentOut.model_validate(agent).model_copy(update={"call_count": call_count})


@app.delete("/admin/agents/{agent_id}")
def delete_agent(
    agent_id: uuid.UUID,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    agent = get_agent_or_404(db, agent_id)

    # Block deletion if ANY call belongs to this agent — either by user_id, or
    # recorded on one of their devices (deleting that device would orphan the call).
    agent_devices = db.query(models.Device.id).filter(models.Device.user_id == agent.id)
    call_count = (
        db.query(func.count(models.Call.id))
        .filter(or_(
            models.Call.user_id == agent.id,
            models.Call.device_id.in_(agent_devices),
        ))
        .scalar()
    )
    if call_count > 0:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete: this agent has {call_count} calls. Disable them instead.",
        )

    # Zero calls: remove their device rows, then the agent. No calls/recordings touched.
    db.query(models.Device).filter(models.Device.user_id == agent.id).delete(synchronize_session=False)
    db.query(models.User).filter(models.User.id == agent.id).delete(synchronize_session=False)
    db.commit()
    return {"deleted": str(agent_id)}


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


@app.post("/admin/change-password")
def change_password(
    data: ChangePasswordIn,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    # Changes the logged-in admin's own password (identity comes from the token).
    # Wrong current password is a 400, not a 401: a 401 means "session gone" to the
    # dashboard and would log the admin out. Existing tokens stay valid.
    if not verify_password(data.current_password, admin.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if len(data.new_password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"New password must be at least {MIN_PASSWORD_LENGTH} characters",
        )
    if data.new_password == data.current_password:
        raise HTTPException(status_code=400, detail="New password must be different from the current password")

    admin.password_hash = hash_password(data.new_password)
    db.commit()
    return {"ok": True}


# ---------- the endpoint the phone app calls ----------

@app.post("/calls/batch")
def receive_calls(
    batch: BatchIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if not batch.calls:
        return {"received": 0, "need_recording": []}

    rows = []
    for c in batch.calls:
        # Missed/rejected/blocked: any reported duration is ring time, not a call.
        if is_no_recording_direction(c.direction):
            c.duration_sec = 0
        status = "pending" if c.duration_sec > 0 else "not_needed"
        rows.append({
            "device_id": batch.device_id,
            "user_id": user.id,
            "client_call_id": c.client_call_id,
            "phone_number": c.phone_number,
            "contact_name": c.contact_name,
            "direction": c.direction,
            "started_at": c.started_at,
            "duration_sec": c.duration_sec,
            "recording_status": status,
        })

    # Insert all calls, but SKIP any that already exist (same device + call id).
    # This is the duplicate-proofing in action — the app can resend safely.
    stmt = pg_insert(models.Call).values(rows)
    stmt = stmt.on_conflict_do_nothing(constraint="uq_device_call")
    db.execute(stmt)
    db.commit()

        # Only ask the app for recordings we don't already have.
    client_ids = [c.client_call_id for c in batch.calls if c.duration_sec > 0]
    already_have = set(
        row.client_call_id
        for row in db.query(models.Call.client_call_id)
        .filter(
            models.Call.device_id == batch.device_id,
            models.Call.client_call_id.in_(client_ids),
            models.Call.recording_status == "uploaded",
        )
        .all()
    )
    need_recording = [cid for cid in client_ids if cid not in already_have]
    return {"received": len(rows), "need_recording": need_recording}


# Heartbeat: the app pings this so "last synced" reflects a live phone even when
# there are no new calls. Separate from /calls/batch; touches only the caller's device.
@app.post("/sync/heartbeat")
def sync_heartbeat(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    now = datetime.now(timezone.utc)
    updated = (
        db.query(models.Device)
        .filter(models.Device.user_id == user.id)
        .update({models.Device.last_synced_at: now}, synchronize_session=False)
    )
    db.commit()
    if not updated:  # no registered device yet — nothing to record
        return {"status": "no_device", "synced_at": None}
    return {"status": "ok", "synced_at": now.astimezone(IST)}


@app.post("/recordings/upload")
def upload_recording(
    device_id: str = Form(...),
    client_call_id: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    # Find the call this recording belongs to.
    call = (
        db.query(models.Call)
        .filter(
            models.Call.device_id == device_id,
            models.Call.client_call_id == client_call_id,
        )
        .first()
    )
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")

    # Save the audio file to cloud storage (Supabase), named by call id.
    # AMR/3GP recordings get transcoded to M4A first — browsers can't play them,
    # so the dashboard player would be dead for anything a recorder app like
    # Cube ACR produced. Every other format is stored exactly as it arrived.
    # This handler is a plain `def`, so FastAPI already runs it in a worker
    # thread: the ffmpeg call can't block the event loop.
    ext = audio_convert.extension_of(file.filename) or ".m4a"
    contents = file.file.read()
    content_type = file.content_type or audio_convert.content_type_for(ext)

    if audio_convert.needs_conversion(file.filename, file.content_type):
        try:
            contents = audio_convert.to_m4a(contents, ext)
            ext = audio_convert.TARGET_EXTENSION
            content_type = audio_convert.TARGET_CONTENT_TYPE
        except Exception:
            # Never lose a recording: keep the original so it can still be
            # downloaded, even though the browser player won't handle it.
            logging.exception("Recording conversion failed for call %s; storing original", call.id)

    stored_name = f"{call.id}{ext}"
    storage.upload_file(stored_name, contents, content_type)

    # Record it in the DB (or update if it already exists).
    existing = db.query(models.Recording).filter(models.Recording.call_id == call.id).first()
    if existing:
        existing.storage_key = stored_name
        existing.size_bytes = len(contents)
        existing.mime_type = content_type
    else:
        db.add(models.Recording(
            call_id=call.id,
            storage_key=stored_name,
            size_bytes=len(contents),
            mime_type=content_type,
        ))
    call.recording_status = "uploaded"
    db.commit()

    return {"status": "uploaded", "size_bytes": len(contents)}


# Retry list for the app: this user's calls that should have audio but don't yet.
# Read-only. The user comes from the token (never from the query), same as /calls/batch.
PENDING_RECORDINGS_WINDOW = timedelta(days=7)
PENDING_RECORDINGS_MAX = 500


class PendingRecordingOut(BaseModel):
    client_call_id: str
    phone_number: Optional[str]
    contact_name: Optional[str]
    started_at: Optional[datetime]
    duration_sec: int

    class Config:
        from_attributes = True


@app.get("/recordings/pending", response_model=list[PendingRecordingOut])
def pending_recordings(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    since = datetime.now(timezone.utc) - PENDING_RECORDINGS_WINDOW
    return (
        db.query(models.Call)
        .filter(
            models.Call.user_id == user.id,
            models.Call.duration_sec > 0,
            # Missed/rejected/blocked never have audio, whatever duration was stored.
            ~func.lower(func.trim(models.Call.direction)).in_(NO_RECORDING_DIRECTIONS),
            or_(
                models.Call.recording_status.is_(None),
                models.Call.recording_status.notin_(("uploaded", "not_needed")),
            ),
            models.Call.started_at >= since,
        )
        .order_by(models.Call.started_at.desc())
        .limit(PENDING_RECORDINGS_MAX)
        .all()
    )


@app.get("/admin/calls/{call_id}/recording")
def get_recording(
    call_id: str,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    rec = db.query(models.Recording).filter(models.Recording.call_id == call_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="No recording")
    try:
        data = storage.download_file(rec.storage_key)
    except Exception:
        raise HTTPException(status_code=404, detail="File missing")
    # The stored key's extension is the truth about what the bytes are; a row's
    # mime_type may predate conversion or have come from a sloppy client.
    return Response(
        content=data,
        media_type=audio_convert.content_type_for(rec.storage_key, rec.mime_type),
    )


# ---------- what the admin dashboard will call ----------

class CallPage(BaseModel):
    items: list[CallOut]
    total: int  # all calls matching the filters, ignoring limit/offset


# Dates without an explicit offset are taken as India time (IST has no DST).
IST = timezone(timedelta(hours=5, minutes=30))


# The /admin/calls WHERE clause, shared with the CSV export so both always match.
def filter_calls(
    q,
    user_id: Optional[str] = None,
    direction: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
):
    if user_id:
        q = q.filter(models.Call.user_id == user_id)
    if direction:
        q = q.filter(models.Call.direction == direction)
    if search and search.strip():
        # Escape LIKE wildcards so "%" or "_" in the search box match literally.
        term = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{term}%"
        q = q.filter(or_(
            models.Call.phone_number.ilike(pattern, escape="\\"),
            models.Call.contact_name.ilike(pattern, escape="\\"),
        ))
    if start_date:
        if start_date.tzinfo is None:
            start_date = start_date.replace(tzinfo=IST)
        q = q.filter(models.Call.started_at >= start_date)
    if end_date:
        if end_date.tzinfo is None:
            end_date = end_date.replace(tzinfo=IST)
        q = q.filter(models.Call.started_at <= end_date)
    return q


# Columns the dashboard table may sort by; anything else falls back to the default.
SORTABLE_CALL_COLUMNS = {
    "started_at": models.Call.started_at,
    "duration_sec": models.Call.duration_sec,
}


@app.get("/admin/calls", response_model=CallPage)
def list_calls(
    user_id: Optional[str] = None,
    direction: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    sort_by: Optional[str] = None,
    sort_dir: Optional[str] = None,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    q = filter_calls(db.query(models.Call), user_id, direction, search, start_date, end_date)

    total = q.order_by(None).count()

    # Default (and fallback for unknown values) is newest-first; id keeps paging stable on ties.
    column = SORTABLE_CALL_COLUMNS.get(sort_by, models.Call.started_at)
    ordering = column.asc() if sort_dir == "asc" else column.desc()
    order = [ordering, models.Call.id]
    if column is not models.Call.started_at:
        order.insert(1, models.Call.started_at.desc())  # equal durations: newest first

    # joinedload pulls each call's user in the same query (no N+1 for agent_name).
    rows = (
        q.options(joinedload(models.Call.user))
        .order_by(*order)
        .limit(limit)
        .offset(offset)
        .all()
    )
    items = [
        CallOut.model_validate(c).model_copy(
            update={"agent_name": c.user.name if c.user else None}
        )
        for c in rows
    ]
    return CallPage(items=items, total=total)


EXPORT_HEADER = ["Date & time (IST)", "Agent", "Phone/Contact", "Direction", "Duration", "Recording"]
EXPORT_CHUNK = 500  # rows fetched from the DB (and written out) at a time


def csv_safe(value: str) -> str:
    # Stop Excel from running a cell as a formula (CSV injection).
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def export_row(call: models.Call, agent_name: Optional[str]) -> list[str]:
    started = call.started_at.astimezone(IST).strftime("%Y-%m-%d %H:%M") if call.started_at else ""
    name = call.contact_name or "Unknown"
    contact = f"{name} ({call.phone_number})" if call.phone_number else name
    sec = max(call.duration_sec or 0, 0)
    return [
        started,
        csv_safe(agent_name or ""),
        csv_safe(contact),
        call.direction or "",
        f"{sec // 60}:{sec % 60:02d}",
        "Yes" if call.recording_status == "uploaded" else "No",
    ]


# Same filters as /admin/calls, no pagination: every matching call as a CSV download.
@app.get("/admin/calls/export")
def export_calls(
    user_id: Optional[str] = None,
    direction: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    filters = (user_id, direction, search, start_date, end_date)
    if filter_calls(db.query(models.Call), *filters).order_by(None).count() == 0:
        return Response(status_code=204)  # nothing to export; the dashboard says so

    def generate():
        # Own session: the stream outlives the request's dependencies.
        stream_db = SessionLocal()
        try:
            buf = io.StringIO()
            writer = csv.writer(buf)
            buf.write("﻿")  # UTF-8 BOM so Excel reads names/Unicode correctly
            writer.writerow(EXPORT_HEADER)
            q = (
                filter_calls(stream_db.query(models.Call, models.User.name), *filters)
                .outerjoin(models.User, models.User.id == models.Call.user_id)
                .order_by(models.Call.started_at.desc(), models.Call.id)
                .yield_per(EXPORT_CHUNK)  # server-side cursor: never the whole result in memory
            )
            for i, (call, agent_name) in enumerate(q, start=1):
                writer.writerow(export_row(call, agent_name))
                if i % EXPORT_CHUNK == 0:
                    yield buf.getvalue()
                    buf.seek(0)
                    buf.truncate(0)
            yield buf.getvalue()
        finally:
            stream_db.close()

    filename = f"calls_{datetime.now(IST).date().isoformat()}.csv"
    return StreamingResponse(
        generate(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/admin/stats")
def stats(db: Session = Depends(get_db),admin: models.User = Depends(require_admin)):
    rows = (
        db.query(
            models.Call.user_id,
            func.count(models.Call.id).label("total_calls"),
            func.coalesce(func.sum(models.Call.duration_sec), 0).label("total_seconds"),
        )
        .group_by(models.Call.user_id)
        .all()
    )
    return [
        {
            "user_id": r.user_id,
            "total_calls": r.total_calls,
            "total_minutes": round(r.total_seconds / 60, 1),
        }
        for r in rows
    ]



class TopCaller(BaseModel):
    user_id: str
    name: str
    call_count: int


class DailyCount(BaseModel):
    date: str  # YYYY-MM-DD, India time
    count: int


class StatsSummary(BaseModel):
    total_calls: int
    top_caller: Optional[TopCaller]  # None when there are no calls yet
    avg_duration_seconds: float  # over calls with duration > 0; 0 if none
    missed_calls: int
    missed_call_rate: float  # fraction 0..1 (missed ÷ total); 0 if no calls
    daily_counts: list[DailyCount]  # last 14 days incl. today, oldest first


TREND_DAYS = 14


# Dashboard-wide stats. All aggregation happens in SQL; only ~14 small rows come back.
@app.get("/admin/stats/summary", response_model=StatsSummary)
def stats_summary(db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    Call = models.Call

    totals = db.query(
        func.count(Call.id).label("total"),
        func.count(Call.id).filter(Call.direction == "missed").label("missed"),
        func.avg(Call.duration_sec).filter(Call.duration_sec > 0).label("avg_duration"),
    ).one()
    total = totals.total or 0
    missed = totals.missed or 0

    top = (
        db.query(Call.user_id, models.User.name, func.count(Call.id).label("call_count"))
        .join(models.User, models.User.id == Call.user_id)
        .group_by(Call.user_id, models.User.name)
        .order_by(func.count(Call.id).desc(), models.User.name)
        .first()
    )

    # Bucket by the calendar day in India time, so days match what the admin sees.
    today = datetime.now(IST).date()
    first_day = today - timedelta(days=TREND_DAYS - 1)
    since = datetime(first_day.year, first_day.month, first_day.day, tzinfo=IST)
    ist_day = func.date(func.timezone("Asia/Kolkata", Call.started_at))
    rows = (
        db.query(ist_day.label("day"), func.count(Call.id).label("count"))
        .filter(Call.started_at >= since)
        .group_by(ist_day)
        .all()
    )
    by_day = {r.day: r.count for r in rows}
    daily = [
        DailyCount(date=d.isoformat(), count=by_day.get(d, 0))
        for d in (first_day + timedelta(days=i) for i in range(TREND_DAYS))
    ]

    return StatsSummary(
        total_calls=total,
        top_caller=TopCaller(user_id=top.user_id, name=top.name, call_count=top.call_count) if top else None,
        avg_duration_seconds=round(float(totals.avg_duration or 0), 1),
        missed_calls=missed,
        missed_call_rate=round(missed / total, 4) if total else 0.0,
        daily_counts=daily,
    )


MISSED_CALLBACK_DEFAULT_DAYS = 30
MISSED_CALLBACK_CASE_LIMIT = 200  # newest cases returned with their timelines


# Missed-call callback report (rules in missed_callbacks.py). Computed on request
# from the calls table. from/to filter on each case's FIRST missed call; calls up
# to 24h either side are also read so cases at the edges group and resolve correctly.
@app.get("/admin/stats/missed-callbacks")
def missed_callbacks_report(
    from_: Optional[datetime] = Query(default=None, alias="from"),
    to: Optional[datetime] = None,
    agent_id: Optional[str] = None,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    now = datetime.now(timezone.utc)
    # Naive times are India time, as in the calls list filters.
    if to is not None and to.tzinfo is None:
        to = to.replace(tzinfo=IST)
    if from_ is not None and from_.tzinfo is None:
        from_ = from_.replace(tzinfo=IST)
    to = to or now
    from_ = from_ or to - timedelta(days=MISSED_CALLBACK_DEFAULT_DAYS)
    if from_ > to:
        raise HTTPException(status_code=400, detail="'from' must be before 'to'")

    # The waiting list ignores from/to: it is every case still open now, so the
    # query also covers the last 24h (plus the 24h before, which can hold the
    # first miss of a case those calls belong to).
    window = missed_callbacks.CASE_WINDOW
    Call = models.Call
    q = db.query(
        Call.id, Call.user_id, Call.phone_number, Call.contact_name,
        Call.direction, Call.started_at, Call.duration_sec,
    ).filter(
        Call.phone_number.isnot(None),
        Call.started_at >= min(from_, now - window) - window,
        Call.started_at <= max(to + window, now),
    )
    if agent_id:
        q = q.filter(Call.user_id == agent_id)
    # Times go out in India time, like the calls list. Converting the instant's
    # zone changes no comparison the case logic makes.
    rows = [
        missed_callbacks.CallRow(**{**r._asdict(), "started_at": r.started_at.astimezone(IST)})
        for r in q.all()
    ]

    all_cases = missed_callbacks.build_cases(rows, now)
    cases = [c for c in all_cases if from_ <= c.first_missed_at <= to]
    waiting = [c for c in all_cases if c.status == "waiting"]  # all under 24h old
    user_ids = {c.user_id for c in cases + waiting}
    names = dict(
        db.query(models.User.id, models.User.name).filter(models.User.id.in_(user_ids)).all()
    ) if user_ids else {}
    report = missed_callbacks.summarise(cases, names, now)
    report["waiting"] = missed_callbacks.waiting_list(waiting, names, now)
    report.update(missed_callbacks.case_list(cases, names, MISSED_CALLBACK_CASE_LIMIT))
    return report


class AgentHealth(BaseModel):
    user_id: str
    name: str
    answered_calls: int  # calls in the window that should have a recording
    recordings: int  # of those, uploaded
    missing: int  # answered_calls - recordings
    uploading: int  # pending calls received within the grace period (not counted as missing)
    coverage: Optional[float]  # recordings ÷ answered_calls (0..1); None if no answered calls
    recording_badge: str  # good / low / none / no_calls
    last_synced_at: Optional[datetime]  # device heartbeat, else newest call received (IST)
    last_call_at: Optional[datetime]  # newest call start time (IST)
    sync_badge: str  # active / stale / critical / no_data


class HealthReport(BaseModel):
    days: int
    generated_at: datetime  # IST
    agents: list[AgentHealth]


RECORDING_GRACE = timedelta(hours=1)  # a pending call this fresh is still uploading, not missing
GOOD_COVERAGE = 0.8
STALE_AFTER = timedelta(hours=24)
CRITICAL_AFTER = timedelta(hours=72)


def recording_badge(answered: int, recordings: int) -> str:
    if answered == 0:
        return "no_calls"
    if recordings == 0:
        return "none"
    return "good" if recordings / answered >= GOOD_COVERAGE else "low"


# "Last sync" is Devices.last_synced_at, written by /sync/heartbeat. For a phone that
# hasn't pinged yet, the newest call the server received (calls.created_at) stands in.
def sync_badge(last_synced_at: Optional[datetime], now: datetime) -> str:
    if last_synced_at is None:
        return "no_data"
    age = now - last_synced_at
    if age > CRITICAL_AFTER:
        return "critical"
    return "stale" if age >= STALE_AFTER else "active"


# Recording gaps + sync health per active agent. Aggregation is one grouped query.
@app.get("/admin/health", response_model=HealthReport)
def health_report(
    days: int = Query(default=7, ge=1, le=90),
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    Call = models.Call
    now = datetime.now(timezone.utc)
    window_start = now - timedelta(days=days)
    in_window = Call.started_at >= window_start
    # Answered = incoming/outgoing with talk time. Only these expect a recording,
    # so only these form the coverage denominator (and numerator).
    answered = (
        in_window
        & func.lower(func.trim(Call.direction)).in_(ANSWERED_DIRECTIONS)
        & (Call.duration_sec > 0)
    )
    uploading = (Call.recording_status == "pending") & (Call.created_at >= now - RECORDING_GRACE)

    per_user = (
        db.query(
            Call.user_id.label("user_id"),
            func.count(Call.id).filter(answered, ~uploading).label("answered"),
            func.count(Call.id).filter(answered, Call.recording_status == "uploaded").label("recordings"),
            func.count(Call.id).filter(answered, uploading).label("uploading"),
            func.max(Call.created_at).label("last_synced_at"),  # all time, not just the window
            func.max(Call.started_at).label("last_call_at"),
        )
        .group_by(Call.user_id)
        .subquery()
    )
    heartbeat = (
        db.query(
            models.Device.user_id.label("user_id"),
            func.max(models.Device.last_synced_at).label("last_heartbeat_at"),
        )
        .group_by(models.Device.user_id)
        .subquery()
    )
    rows = (
        db.query(
            models.User.id,
            models.User.name,
            func.coalesce(per_user.c.answered, 0).label("answered"),
            func.coalesce(per_user.c.recordings, 0).label("recordings"),
            func.coalesce(per_user.c.uploading, 0).label("uploading"),
            func.coalesce(heartbeat.c.last_heartbeat_at, per_user.c.last_synced_at).label("last_synced_at"),
            per_user.c.last_call_at,
        )
        .outerjoin(per_user, per_user.c.user_id == models.User.id)
        .outerjoin(heartbeat, heartbeat.c.user_id == models.User.id)
        .filter(models.User.role == "agent", models.User.is_active.is_(True))
        .order_by(models.User.name)
        .all()
    )

    def ist(dt: Optional[datetime]) -> Optional[datetime]:
        return dt.astimezone(IST) if dt else None

    agents = []
    for r in rows:
        # An upload counted for a call that is (oddly) not "expected" can't push coverage past 100%.
        recordings = min(r.recordings, r.answered)
        agents.append(AgentHealth(
            user_id=r.id,
            name=r.name,
            answered_calls=r.answered,
            recordings=recordings,
            missing=r.answered - recordings,
            uploading=r.uploading,
            coverage=round(recordings / r.answered, 4) if r.answered else None,
            recording_badge=recording_badge(r.answered, recordings),
            last_synced_at=ist(r.last_synced_at),
            last_call_at=ist(r.last_call_at),
            sync_badge=sync_badge(r.last_synced_at, now),
        ))
    return HealthReport(days=days, generated_at=now.astimezone(IST), agents=agents)
