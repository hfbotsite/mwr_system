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
* ``POST /leads/{id}/to-pool``          require_permission("leads:assign") + TM scope (D-042)
* ``GET /funnels/{type}/stages``        require_permission("funnel:read")
* ``POST /users/{id}/funnel/{type}/stages``  require_permission("funnel:write") + scope
* ``GET /users/{id}/funnel/{type}``     require_permission("funnel:read") + scope
* ``POST /users/{id}/registration/status``   require_permission("registrations:verify") + scope
* ``GET /users/{id}/registration[/history]`` require_permission("registrations:read") + scope
* ``POST|GET /users/{id}/consultations``     require_permission("funnel:write|read") + scope
* ``POST /users/{id}/mentor``            require_permission("teams:manage") + scope
* ``GET /users/{id}/mentors``            require_permission("teams:read") + scope
* ``GET /countries``                     require_permission("countries:read")
* ``POST|PATCH /countries[/{id}]``       require_permission("countries:manage")
* ``POST /links``                        require_permission("links:manage")
* ``GET /links``                         require_permission("links:manage") + scope
* ``PATCH /links/{id}``                  require_permission("links:manage") + scope
* ``POST /notifications/send``           require_permission("notifications:send") + scope
* ``GET /users/{id}/notifications``      require_permission("notifications:send") + scope
* ``GET /intents``                       any authorized principal (reference)
* ``GET /users/{id}/intents``            require_permission("funnel:read") + scope
* ``POST /miniapp/auth``                 public (Telegram initData, verified server-side)
* ``/me/*`` (MVP-006)                    principal-based self-service, NO permissions:
                                         GET /me/profile|/me/intents|/me/registration|
                                         /me/consents|/me/countries,
                                         PATCH /me, POST /me/intents|/me/consultations|
                                         /me/consents — user principal acts on THEMSELVES
                                         (foreign user_id → 403); service principal MUST
                                         pass explicit user_id (else 422)
* ``GET /users/{id}/consents``           require_permission("funnel:read") + scope
* ``GET /users`` (list)                  require_permission("users:read") + D-018 scope
* ``GET /users/{id}/full``               require_permission("users:read") + D-018 scope
* ``POST|DELETE /users/{id}/roles``      require_permission("roles:assign") (owner)
* ``GET /admin/stats``                   require_permission("users:read") AND
                                         require_permission("leads:read") + scope
* ``GET /analytics/*`` (MVP-009)         require_permission("analytics:read")
                                         (owner/TM global-team scope; analyst aggregated)
* ``POST /content/publications/{id}/retry``  require_permission("content:publish") (failed only)

Row-level scoping lives in app.services.access (MVP-002); share-link
scoping is implemented in app.api.v1.links (MVP-004).
"""

from fastapi import APIRouter

from app.api.v1 import (
    admin,
    analytics,
    auth,
    content,
    countries,
    funnels,
    intents,
    leads,
    links,
    media_upload,
    miniapp,
    notifications,
    registrations,
    roles,
    teams,
    users,
)

router = APIRouter(prefix="/api/v1")
router.include_router(auth.router)
router.include_router(roles.router)
router.include_router(users.router)
router.include_router(teams.router)
router.include_router(leads.router)
router.include_router(funnels.router)
router.include_router(registrations.router)
router.include_router(countries.router)
router.include_router(links.router)
router.include_router(notifications.router)
router.include_router(intents.router)
router.include_router(miniapp.router)
router.include_router(admin.router)
router.include_router(content.router)
router.include_router(media_upload.router)
router.include_router(analytics.router)
