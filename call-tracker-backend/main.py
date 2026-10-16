from datetime import datetime
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, joinedload

from database import get_db, engine, Base
from fastapi.middleware.cors import CORSMiddleware
import models
from fastapi.security import OAuth2PasswordRequestForm
from auth import verify_password, create_token, get_current_user, require_admin,hash_password
import os
from fastapi import UploadFile, File, Form
from fastapi.responses import FileResponse


Base.metadata.create_all(bind=engine)  # safety: ensure tables exist

app = FastAPI(title="Call Tracker API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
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
    password: str


class AgentOut(BaseModel):
    id: str
    name: str
    email: str
    role: str
    is_active: bool

    class Config:
        from_attributes = True


@app.get("/")
def health():
    return {"status": "ok", "service": "call-tracker"}

@app.post("/auth/login")
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.email == form.username.lower()).first()
    if not user or not verify_password(form.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account disabled")
    token = create_token(user_id=user.id, role=user.role)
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


@app.post("/devices/register")
def register_device(
    device: DeviceIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    # One device per user for now: reuse if it exists, else create.
    existing = db.query(models.Device).filter(models.Device.user_id == user.id).first()
    if existing:
        existing.brand = device.brand or existing.brand
        existing.model = device.model or existing.model
        existing.android_version = device.android_version or existing.android_version
        existing.tracked_sim_id = device.tracked_sim_id or existing.tracked_sim_id
        db.commit()
        return {"device_id": existing.id}

    new_device = models.Device(
        user_id=user.id,
        brand=device.brand,
        model=device.model,
        android_version=device.android_version,
        tracked_sim_id=device.tracked_sim_id,
    )
    db.add(new_device)
    db.commit()
    db.refresh(new_device)
    return {"device_id": new_device.id}


@app.post("/admin/agents", response_model=AgentOut)
def create_agent(
    agent: AgentIn,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    # Don't allow duplicate emails.
    existing = db.query(models.User).filter(models.User.email == agent.email.lower()).first()
    if existing:
        raise HTTPException(status_code=400, detail="A user with this email already exists")

    new_agent = models.User(
        name=agent.name,
        email=agent.email.lower(),
        password_hash=hash_password(agent.password),
        role="agent",
        is_active=True,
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
    return (
        db.query(models.User)
        .filter(models.User.role == "agent")
        .order_by(models.User.name)
        .all()
    )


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

    # Save the audio file to the local folder, named by call id.
    ext = os.path.splitext(file.filename or "")[1] or ".m4a"
    stored_name = f"{call.id}{ext}"
    stored_path = os.path.join(RECORDINGS_DIR, stored_name)
    with open(stored_path, "wb") as f:
        contents = file.file.read()
        f.write(contents)

    # Record it in the DB (or update if it already exists).
    existing = db.query(models.Recording).filter(models.Recording.call_id == call.id).first()
    if existing:
        existing.storage_key = stored_name
        existing.size_bytes = len(contents)
    else:
        db.add(models.Recording(
            call_id=call.id,
            storage_key=stored_name,
            size_bytes=len(contents),
            mime_type=file.content_type,
        ))
    call.recording_status = "uploaded"
    db.commit()

    return {"status": "uploaded", "size_bytes": len(contents)}


@app.get("/admin/calls/{call_id}/recording")
def get_recording(
    call_id: str,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    rec = db.query(models.Recording).filter(models.Recording.call_id == call_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="No recording")
    path = os.path.join(RECORDINGS_DIR, rec.storage_key)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="File missing")
    return FileResponse(path, media_type=rec.mime_type or "audio/mp4")


# ---------- what the admin dashboard will call ----------

@app.get("/admin/calls", response_model=list[CallOut])
def list_calls(
    user_id: Optional[str] = None,
    direction: Optional[str] = None,
    limit: int = Query(default=50, le=500),
    offset: int = 0,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    # joinedload pulls each call's user in the same query (no N+1 for agent_name).
    q = db.query(models.Call).options(joinedload(models.Call.user))
    if user_id:
        q = q.filter(models.Call.user_id == user_id)
    if direction:
        q = q.filter(models.Call.direction == direction)
    q = q.order_by(models.Call.started_at.desc()).limit(limit).offset(offset)
    return [
        CallOut.model_validate(c).model_copy(
            update={"agent_name": c.user.name if c.user else None}
        )
        for c in q.all()
    ]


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

import os
@app.post("/setup/create-first-admin")
def setup_first_admin(
    name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    setup_key: str = Form(...),
    db: Session = Depends(get_db),
):
    # Simple guard so randoms can't call this.
    if setup_key != "jamsheed-setup-2026":
        raise HTTPException(status_code=403, detail="Invalid setup key")

    # Only allow if no admin exists yet.
    existing_admin = db.query(models.User).filter(models.User.role == "admin").first()
    if existing_admin:
        raise HTTPException(status_code=400, detail="An admin already exists")

    from auth import hash_password
    admin = models.User(
        name=name,
        email=email.lower(),
        password_hash=hash_password(password),
        role="admin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    return {"status": "admin created", "email": email.lower()}