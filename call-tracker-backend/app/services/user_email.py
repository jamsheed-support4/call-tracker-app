"""How user emails are stored and compared.

Emails are written lowercase, and "is this email taken?" ignores case, so
Asha@x.test and asha@x.test can never be two different users. The DB's
users_email_key constraint is case-sensitive; rows written before emails were
normalised could differ only by case, which is why the lookup lowers the
stored side too.
"""
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session


def normalize_email(email: str) -> str:
    """The form an email is stored in."""
    return email.lower()


def email_taken(db: Session, email: str, exclude_id: Optional[str] = None) -> bool:
    """Whether a user (other than exclude_id) has this email, ignoring case."""
    from app import models  # local import, as in connect_code: keep import order simple

    q = db.query(models.User.id).filter(func.lower(models.User.email) == normalize_email(email))
    if exclude_id is not None:
        q = q.filter(models.User.id != exclude_id)
    return q.first() is not None
