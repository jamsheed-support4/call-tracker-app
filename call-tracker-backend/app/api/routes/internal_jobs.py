"""Internal job triggers (/internal/jobs/*), for an external cron and manual runs.

Protected by INTERNAL_JOB_TOKEN in the X-Internal-Job-Token header, and by
nothing else: login tokens and the integration key aren't accepted here. Unset
token = the endpoints are off (503), never open.

Safe to call next to the in-process scheduler (app/scheduler.py), e.g. every
30 minutes from cron plus once at each office day's end: a slot already
recorded is a no-op; after office hours the call runs that day's end-of-day
close once if it hasn't run yet, and otherwise does nothing (200).
"""
import secrets
from dataclasses import asdict
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Security, status
from fastapi.security import APIKeyHeader
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core import config
from app.core.constants import IST
from app.services import status_check_service

router = APIRouter()

job_token_header = APIKeyHeader(name="X-Internal-Job-Token", auto_error=False)

JOBS_DISABLED = "Internal jobs are not enabled"
INVALID_JOB_TOKEN = "Invalid or missing job token"


def require_job_token(token: Optional[str] = Security(job_token_header)) -> None:
    expected = config.office_settings.job_token()
    if expected is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=JOBS_DISABLED)
    if not token or not secrets.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=INVALID_JOB_TOKEN)


@router.post("/internal/jobs/status-check", dependencies=[Depends(require_job_token)])
def status_check(db: Session = Depends(get_db)):
    """Inside office hours: record the current slot for every active agent.
    After office hours: close the finished office day's open offline episodes
    and alerts if that hasn't happened yet (see status_check_service.run_job).
    status: ran / already_recorded / end_of_day_closed / outside_office_hours
    (nothing to do) / locked (another run is in progress)."""
    result = status_check_service.run_job(db)
    body = asdict(result)
    body["slot_at"] = result.slot_at.astimezone(IST) if result.slot_at else None
    return body
