# Multi-stage image (MVP-001b):
#   base — runtime image for the API service;
#   dev  — adds tests/ and runs pytest (compose service `api-test`).
# NOTE: requirements.lock includes dev/test dependencies too (pytest, httpx,
# aiosqlite, ...) — acceptable at MVP scale; split prod/dev lockfiles later.

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Lockfile first for layer caching: deps only reinstall when it changes.
COPY requirements.lock ./
RUN python -m pip install --no-cache-dir -r requirements.lock

COPY pyproject.toml alembic.ini ./
COPY app ./app
COPY alembic ./alembic
RUN python -m pip install --no-cache-dir --no-deps -e .

RUN useradd --create-home --shell /bin/bash appuser
# Media storage root (MVP-013): pre-create owned by appuser so the first
# mount of the tgi_media named volume inherits the ownership (Docker copies
# image content+ownership into an empty named volume; a root-owned volume
# would make uploads fail with PermissionError under USER appuser).
RUN mkdir -p /app/media_storage && chown appuser:appuser /app/media_storage
USER appuser

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]


FROM base AS dev

COPY tests ./tests

CMD ["python", "-m", "pytest", "-v"]
