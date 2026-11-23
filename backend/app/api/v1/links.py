"""Share-link endpoints (MVP-004, D-015).

Business rules: ATTRIBUTION_MODEL.md, DEEP_LINKS.md. A share link is a
generated tagged link (``https://t.me/{BOT_USERNAME}?start=<code>``);
the deep-link payload is the opaque ``code``.

* referrer_type='partner' requires ``referrer_user_id`` AND that user must
  hold the partner role (else 422) — partner links create Personal leads
  (ТЗ §4.8, D-015a); 'user'/'system' links route leads to the Central pool.
* Row scoping (server-side, AGENTS.md invariant 9): project owner /
  team_manager see all links; partner / sales_manager only links they
  created themselves. A partner may deactivate only his own link.
* Campaign fields are immutable after creation (recorded touch events must
  stay interpretable); the only mutable field is ``is_active`` (soft
  deactivation — an inactive link is treated as direct by the bot).
"""

import secrets
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, ServicePrincipal, require_permission
from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.models.identity import User
from app.models.marketing import LINK_SOURCES, ShareLink
from app.schemas.marketing import ShareLinkCreate, ShareLinkOut, ShareLinkUpdate
from app.services.access import user_role_codes

router = APIRouter()

PARTNER_REFERRER_REQUIRED_DETAIL = (
    "referrer_type='partner' requires referrer_user_id"
)
REFERRER_NOT_PARTNER_DETAIL = "referrer_user_id must have the partner role"
UNKNOWN_REFERRER_DETAIL = "referrer_user_id does not exist"
UNKNOWN_LINK_DETAIL = "Share link not found"
LINK_FORBIDDEN_DETAIL = "Access to this share link is denied"

# Unambiguous lowercase alphabet: no 0/o, 1/l/i (misreading-resistant for
# copy-paste and voice). 29^10 is far beyond any realistic link volume.
CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
CODE_LENGTH = 10
_CODE_GENERATION_ATTEMPTS = 5


def generate_share_link_code() -> str:
    """Opaque deep-link payload (DEEP_LINKS.md §2): 10 unambiguous chars."""
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def share_link_url(link: ShareLink, settings: Settings) -> str:
    return f"https://t.me/{settings.bot_username}?start={link.code}"


def link_to_out(link: ShareLink, settings: Settings) -> ShareLinkOut:
    out = ShareLinkOut(
        id=link.id,
        code=link.code,
        url=share_link_url(link, settings),
        source=link.source,
        campaign=link.campaign,
        ad_group=link.ad_group,
        creative=link.creative,
        language=link.language,
        destination_funnel=link.destination_funnel,
        referrer_type=link.referrer_type,
        referrer_user_id=link.referrer_user_id,
        referrer_handle=link.referrer_handle,
        post=link.post,
        is_active=link.is_active,
        created_by=link.created_by,
        created_at=link.created_at,
    )
    return out


def _is_full_scope(principal: Principal) -> bool:
    """owner / team_manager / service principals see all links."""
    if isinstance(principal, ServicePrincipal):
        return True
    roles = user_role_codes(principal)
    return "owner" in roles or "team_manager" in roles


async def _validate_referrer(
    session: AsyncSession, payload: ShareLinkCreate
) -> None:
    if payload.referrer_type == "partner":
        if payload.referrer_user_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=PARTNER_REFERRER_REQUIRED_DETAIL,
            )
    if payload.referrer_user_id is None:
        return
    user = await session.get(User, payload.referrer_user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=UNKNOWN_REFERRER_DETAIL,
        )
    if payload.referrer_type == "partner" and "partner" not in {
        role.code for role in user.roles
    }:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=REFERRER_NOT_PARTNER_DETAIL,
        )


@router.post(
    "/links",
    response_model=ShareLinkOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_share_link(
    payload: ShareLinkCreate,
    principal: Principal = Depends(require_permission("links:manage")),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ShareLinkOut:
    if payload.source not in LINK_SOURCES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="unknown source",
        )
    await _validate_referrer(session, payload)

    created_by = (
        None if isinstance(principal, ServicePrincipal) else principal.user.id
    )
    link = ShareLink(
        **payload.model_dump(),
        code=generate_share_link_code(),
        created_by=created_by,
    )
    session.add(link)
    # secrets-based codes collide with negligible probability; retry a few
    # times on the unique constraint before giving up (500).
    for attempt in range(_CODE_GENERATION_ATTEMPTS):
        try:
            await session.commit()
            break
        except IntegrityError as exc:
            await session.rollback()
            if attempt == _CODE_GENERATION_ATTEMPTS - 1:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="could not generate a unique link code",
                ) from exc
            link.code = generate_share_link_code()
            session.add(link)
    await session.refresh(link)
    return link_to_out(link, settings)


@router.get("/links", response_model=list[ShareLinkOut])
async def list_share_links(
    source: Optional[str] = None,
    principal: Principal = Depends(require_permission("links:manage")),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> list[ShareLinkOut]:
    stmt = select(ShareLink).order_by(ShareLink.id)
    if not _is_full_scope(principal):
        # partner / sales_manager: only links they created themselves.
        stmt = stmt.where(ShareLink.created_by == principal.user.id)
    if source is not None:
        stmt = stmt.where(ShareLink.source == source)
    links = (await session.execute(stmt)).scalars().all()
    return [link_to_out(link, settings) for link in links]


@router.patch("/links/{link_id}", response_model=ShareLinkOut)
async def update_share_link(
    link_id: int,
    payload: ShareLinkUpdate,
    principal: Principal = Depends(require_permission("links:manage")),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ShareLinkOut:
    link = await session.get(ShareLink, link_id)
    if link is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=UNKNOWN_LINK_DETAIL
        )
    if not _is_full_scope(principal) and link.created_by != principal.user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=LINK_FORBIDDEN_DETAIL
        )
    link.is_active = payload.is_active
    await session.commit()
    await session.refresh(link)
    return link_to_out(link, settings)
