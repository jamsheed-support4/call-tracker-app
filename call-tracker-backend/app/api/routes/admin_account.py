from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db, require_admin
from app.core import rate_limit
from app.schemas.auth import ChangePasswordIn
from app.services import auth_service
from app.services.errors import ValidationFailed, WrongPassword

router = APIRouter()


@router.post("/admin/change-password")
def change_password(
    data: ChangePasswordIn,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    # Changes the logged-in admin's own password (identity comes from the token).
    # Wrong current password is a 400, not a 401: a 401 means "session gone" to the
    # dashboard and would log the admin out. Existing tokens stay valid.
    #
    # Wrong current passwords are throttled per admin (not per IP), so a stolen
    # token can't be used to guess the password: 429 before any check once
    # blocked. Only a successful change clears the count.
    key = rate_limit.change_password_key(admin.id)
    wait = rate_limit.login.retry_after(key)
    if wait:
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Please try again in a few minutes.",
            headers={"Retry-After": str(wait)},
        )
    try:
        auth_service.change_password(db, admin, data.current_password, data.new_password)
    except WrongPassword as e:
        rate_limit.login.record_failure(key)
        raise HTTPException(status_code=400, detail=e.message) from e
    except ValidationFailed as e:
        raise HTTPException(status_code=400, detail=e.message) from e
    rate_limit.login.reset(key)
    return {"ok": True}
