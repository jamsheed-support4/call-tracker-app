from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_current_user, get_db, require_uuid
from app.core.constants import IST, is_no_recording_direction
from app.schemas.calls import BatchIn

router = APIRouter()


# ---------- the endpoint the phone app calls ----------

@router.post("/calls/batch")
def receive_calls(
    batch: BatchIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    # Calls may only be filed under one of the caller's own devices.
    require_uuid(batch.device_id, "device_id")
    device_owner = (
        db.query(models.Device.user_id)
        .filter(models.Device.id == batch.device_id)
        .scalar()
    )
    if device_owner is None:
        raise HTTPException(status_code=404, detail="Device not found")
    if device_owner != user.id:
        raise HTTPException(status_code=403, detail="This device belongs to another user")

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
@router.post("/sync/heartbeat")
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
