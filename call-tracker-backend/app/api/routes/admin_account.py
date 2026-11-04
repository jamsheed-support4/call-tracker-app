from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db, require_admin
from app.schemas.auth import ChangePasswordIn
from app.services import auth_service
from app.services.errors import ValidationFailed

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
    try:
        auth_service.change_password(db, admin, data.current_password, data.new_password)
    except ValidationFailed as e:
        raise HTTPException(status_code=400, detail=e.message) from e
    return {"ok": True}
