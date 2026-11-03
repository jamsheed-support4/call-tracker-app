from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db, require_admin
from app.core.constants import MIN_PASSWORD_LENGTH
from app.core.security import hash_password, verify_password
from app.schemas.auth import ChangePasswordIn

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
