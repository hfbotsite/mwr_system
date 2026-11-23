"""Aggregated API v1 router.

There is NO blanket auth dependency here: every endpoint declares its own
requirement explicitly —

* ``/auth/login``                       public
* ``/auth/logout|me``                   Bearer session token
* ``/roles``                            require_permission("roles:read")
* ``POST /users``                       require_permission("users:write")
* ``GET /users/{id}``                   require_permission("users:read")
* ``POST /teams``                       require_permission("teams:manage")
* ``GET /teams, /teams/{id}``           require_permission("teams:read") + scope
* ``POST /teams/{id}/members``          require_permission("teams:manage") + team owner
* ``POST /leads``                       require_permission("leads:create")
* ``GET /leads``                        require_permission("leads:read") + scope
* ``POST /leads/{id}/assign``           require_permission("leads:assign") + scope
* ``GET /funnels/{type}/stages``        require_permission("funnel:read")
* ``POST /users/{id}/funnel/{type}/stages``  require_permission("funnel:write") + scope
* ``GET /users/{id}/funnel/{type}``     require_permission("funnel:read") + scope
* ``POST /users/{id}/registration/status``   require_permission("registrations:verify") + scope
* ``GET /users/{id}/registration[/history]`` require_permission("registrations:read") + scope
* ``POST|GET /users/{id}/consultations``     require_permission("funnel:write|read") + scope
* ``POST /users/{id}/mentor``            require_permission("teams:manage") + scope
* ``GET /users/{id}/mentors``            require_permission("teams:read") + scope

Row-level scoping lives in app.services.access (MVP-002).
"""

from fastapi import APIRouter

from app.api.v1 import auth, funnels, leads, registrations, roles, teams, users

router = APIRouter(prefix="/api/v1")
router.include_router(auth.router)
router.include_router(roles.router)
router.include_router(users.router)
router.include_router(teams.router)
router.include_router(leads.router)
router.include_router(funnels.router)
router.include_router(registrations.router)
