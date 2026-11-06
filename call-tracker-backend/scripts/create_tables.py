"""Removed: tables are no longer created with create_all.

The schema is managed by Alembic. From call-tracker-backend, run:

    alembic upgrade head

(Set DATABASE_URL first — without it, the URL comes from .env, which is production.)
The Docker image does this automatically on start (docker-entrypoint.sh).
"""
import sys

sys.exit(__doc__)
