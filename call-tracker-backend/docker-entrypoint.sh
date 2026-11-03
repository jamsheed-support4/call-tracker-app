#!/bin/sh
# Container start: bring the schema up to date, then run the API.
set -e

alembic upgrade head

# Render injects $PORT; locally defaults to 8000.
# Keep 1 worker while app/core/rate_limit.py is in-memory (each worker would have its own counter).
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*' --workers 1
