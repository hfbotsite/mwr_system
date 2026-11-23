"""Aggregated API v1 router.

Since MVP-001b there is NO blanket auth dependency here: every endpoint
declares its own requirement explicitly —

* ``/auth/login``          public
* ``/auth/logout|me``      Bearer session token
* ``/roles``               require_permission("roles:read")
* ``POST /users``          require_permission("users:write")
* ``GET /users/{id}``      require_permission("users:read")
"""

from fastapi import APIRouter

from app.api.v1 import auth, roles, users

router = APIRouter(prefix="/api/v1")
router.include_router(auth.router)
router.include_router(roles.router)
router.include_router(users.router)
