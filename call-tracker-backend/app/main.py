import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import models  # noqa: F401  (registers every table before create_all)
from app.api.routes import (
    admin_account, admin_agents, admin_calls, admin_health, admin_stats,
    auth, calls, devices, health, recordings,
)
from app.db.migrations import (
    _migrate_connect_codes, _migrate_device_binding, _migrate_unanswered_calls,
)
from app.db.session import Base, engine


Base.metadata.create_all(bind=engine)  # safety: ensure tables exist


# Device binding first: it is pure DDL, and _migrate_connect_codes' backfill runs
# ORM queries that select every User column — including current_device_id.
_migrate_device_binding()
_migrate_connect_codes()
_migrate_unanswered_calls()


app = FastAPI(title="Dialync API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "https://call-tracker-app-pi.vercel.app",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Local folder where recordings are stored (created if missing).
RECORDINGS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "recordings")
os.makedirs(RECORDINGS_DIR, exist_ok=True)


# Order matters: it is the order paths appear in openapi.json.
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(devices.router)
app.include_router(admin_agents.router)
app.include_router(admin_account.router)
app.include_router(calls.router)
app.include_router(recordings.router)
app.include_router(admin_calls.router)
app.include_router(admin_stats.router)
app.include_router(admin_health.router)
