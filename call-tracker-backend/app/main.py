import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import (
    admin_account, admin_agents, admin_calls, admin_health, admin_stats,
    auth, calls, devices, health, integrations, internal_jobs, recordings,
)
from app import scheduler


# The schema is managed by Alembic (alembic upgrade head runs in
# docker-entrypoint.sh before the app starts), not created here.


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The office-hours status check (off with STATUS_CHECK_ENABLED=false).
    jobs = scheduler.start()
    yield
    if jobs is not None:
        jobs.shutdown(wait=False)


app = FastAPI(title="Dialync API", lifespan=lifespan)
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
# Read-only CRM API (X-API-Key). Last, so the paths above keep their order.
app.include_router(integrations.router)
app.include_router(integrations.playback_router)
# Job triggers for an external cron (X-Internal-Job-Token).
app.include_router(internal_jobs.router)
