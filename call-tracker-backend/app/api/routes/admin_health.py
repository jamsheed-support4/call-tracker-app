from dataclasses import asdict

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db, require_admin
from app.schemas.health import HealthReport
from app.services import health_service

router = APIRouter()


# Recording gaps + sync health per active agent (rules in health_service).
@router.get("/admin/health", response_model=HealthReport)
def health_report(
    days: int = Query(default=health_service.DEFAULT_DAYS, ge=1, le=health_service.MAX_DAYS),
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    result = health_service.health_report(db, days)
    return HealthReport(days=days, **asdict(result))
