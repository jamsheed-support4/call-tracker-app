# ---- Dialync backend ----
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# No system ffmpeg needed: audio_convert.py uses the static binary bundled
# with the imageio-ffmpeg pip package. psycopg2-binary needs no gcc/libpq-dev.

WORKDIR /app

# Install deps first so this layer is cached between code changes
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Run as non-root
RUN useradd --create-home appuser \
    && mkdir -p /app/recordings \
    && chown -R appuser /app
USER appuser

EXPOSE 8000

# Render injects $PORT; locally defaults to 8000.
# Keep 1 worker while login_throttle is in-memory (each worker would have its own counter).
# After the restructure, change main:app -> app.main:app
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*' --workers 1"]