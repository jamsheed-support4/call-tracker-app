from sqlalchemy import CheckConstraint, Column, String, Boolean, DateTime, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.session import Base
from app.models.utils import new_uuid, utcnow


# Employees and admins who use the system.
class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=False), primary_key=True, default=new_uuid)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False)

    # Stores the WorkPulse company's employee_code (e.g. OSK-ANG-0001).
    # This is NOT WorkPulse's internal database ID.
    # NULL for standalone Dialync agents.
    # Unique via uq_users_workpulse_employee_id; ck_users_workpulse_employee_id_upper
    # keeps it uppercase, so that index is unique regardless of case (alembic 0010).
    workpulse_employee_id = Column(String(100), nullable=True)
    # Nullable: agents created for connect-code onboarding have no password.
    # Admins always have one.
    password_hash = Column(String)
    role = Column(String, nullable=False, default="agent")  # 'admin' or 'agent'
    # Short pairing code an agent types on their phone (see connect_code.py).
    # Admins leave it NULL; every agent has one. Uniqueness comes from the
    # uq_users_connect_code index in __table_args__ (production has only that
    # index, no separate UNIQUE constraint).
    connect_code = Column(String)
    is_active = Column(Boolean, nullable=False, default=True)
    # The phone this agent is currently paired to. Agent tokens are bound to it,
    # so pairing a new phone cuts off the old one ("newest device wins").
    # Deliberately no ForeignKey: users and devices would reference each other,
    # and deleting an agent's device rows must not trip a constraint here.
    current_device_id = Column(UUID(as_uuid=False))
    created_at = Column(DateTime(timezone=True), default=utcnow)

    devices = relationship("Device", back_populates="user")
    calls = relationship("Call", back_populates="user")

    __table_args__ = (
        Index("uq_users_connect_code", "connect_code", unique=True),
        Index("uq_users_workpulse_employee_id", "workpulse_employee_id", unique=True),
        CheckConstraint("workpulse_employee_id = upper(workpulse_employee_id)",
                        name="ck_users_workpulse_employee_id_upper"),
    )
