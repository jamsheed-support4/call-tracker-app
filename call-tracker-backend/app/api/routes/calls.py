from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_current_user, get_db
from app.core.constants import IST
from app.schemas.calls import BatchIn
from app.schemas.devices import HeartbeatIn
from app.services import call_service, device_service
from app.services.errors import Forbidden, NotFound, ServiceError, Unauthorized, ValidationFailed

router = APIRouter()

_STATUS = {ValidationFailed: 422, NotFound: 404, Forbidden: 403}


# ---------- the endpoint the phone app calls ----------

@router.post("/calls/batch")
def receive_calls(
    batch: BatchIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    # Attributed to the authenticated user; batch.user_id is ignored.
    try:
        result = call_service.receive_batch(
            db, user.id, batch.device_id, [c.model_dump() for c in batch.calls],
        )
    except Unauthorized as e:
        # A replaced device: the same 401 as a stale device-bound token, so the
        # app shows "connected on another phone" and asks to re-pair.
        raise HTTPException(
            status_code=401, detail=e.message, headers={"WWW-Authenticate": "Bearer"},
        ) from e
    except ServiceError as e:
        raise HTTPException(status_code=_STATUS[type(e)], detail=e.message) from e
    device_service.mark_seen(db, user)  # a batch counts as "last seen", like a heartbeat
    return {
        "received": result.received,
        "need_recording": result.need_recording,
        "duplicates_skipped": result.duplicates_skipped,
        "need_recording_keys": result.need_recording_keys,
    }


# Heartbeat: the app pings this so "last synced" reflects a live phone even when
# there are no new calls. Separate from /calls/batch; touches only the caller's active device.
# The body is optional (old app versions send none); newer apps report
# recording_sources, app_version, (v1.3.3+) contacts_permission and (v1.3.4+) device_status. Accepted 24/7: office hours never block sync.
@router.post("/sync/heartbeat")
def sync_heartbeat(
    body: Optional[HeartbeatIn] = Body(default=None),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    sources = body.recording_sources.stored() if body and body.recording_sources else None
    status = body.device_status.stored() if body and body.device_status else None
    synced_at = device_service.record_heartbeat(
        db, user, recording_sources=sources, app_version=body.app_version if body else None,
        contacts_permission=body.contacts_permission if body else None, device_status=status)
    if synced_at is None:  # no registered device yet — nothing to record
        return {"status": "no_device", "synced_at": None}
    return {"status": "ok", "synced_at": synced_at.astimezone(IST)}
