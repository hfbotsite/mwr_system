"""Public health endpoint (no authentication).

``GET /health``        — liveness only (static ok).
``GET /health?deep=1`` — liveness + DB connectivity check (SELECT 1).
"""

from fastapi import APIRouter
from sqlalchemy import text

from app.core.db import get_session_factory

router = APIRouter()


@router.get("/health")
async def health(deep: int = 0) -> dict[str, str]:
    status = "ok"
    if deep:
        try:
            factory = get_session_factory()
            async with factory() as s:
                await s.execute(text("SELECT 1"))
        except Exception:
            status = "db_unreachable"
    return {"status": status}