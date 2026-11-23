"""Aggregated API v1 router. All endpoints require the internal key."""

from fastapi import APIRouter, Depends

from app.core.security import internal_key_auth
from app.api.v1 import roles, users

router = APIRouter(prefix="/api/v1", dependencies=[Depends(internal_key_auth)])
router.include_router(roles.router)
router.include_router(users.router)
