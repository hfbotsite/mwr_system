"""D-044 gate-fix tests (review P1/P2): the [[MWR]] expansion must never
silently drop the attribution (text-path fail-safe), never leak a raw
token fragment at the truncation boundary, and the approval-time caption
gate must reserve the expansion room."""

import httpx
from sqlalchemy import select

from app.services.content import request_publication

from conftest import PROTECTED, bearer, make_user
from tests.test_content_pipeline import make_channel, make_item, FakeMessage
from tests.test_mwr_ref_d044 import ATTR


async def test_token_boundary_no_raw_leak(session, session_factory) -> None:
    """A [[MWR]] token straddling the old [:4000] boundary must be
    expanded before truncation — no raw fragment reaches the text."""
    from app.services.content import (
        process_pending_publications,
        request_publication,
    )
    from app.models.identity import User

    creator = User(
        email="mwr-bnd@example.com", locale="ru", status="active",
        mwr_ref_url="https://mwrlifekz.com/Wanderlog",
    )
    session.add(creator)
    await session.commit()
    await session.refresh(creator)
    channel = await make_channel(session, code="telegram_bnd", chat_id="@bnd")
    # Body engineered so the expanded token lands near the [:4000] cap
    # boundary but everything still fits: title (~17) + filler 3880 +
    # expanded url (30) + attribution (~62) ≈ 3991 ≤ 4000.
    filler = "А" * 3880
    body = filler + "[[MWR]] " + ATTR
    item = await make_item(session, body=body,
                           external_url="https://example.com/bnd")
    item.created_by = creator.id
    await session.commit()
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", creator.id
    )

    captured: dict = {}

    class Bot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            captured["text"] = text
            captured["entities"] = entities
            return FakeMessage()

        async def send_photo(self, chat_id, photo, caption=None, **kwargs):
            raise AssertionError("text post must use send_message")

    outcome = await process_pending_publications(Bot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    text = captured["text"]
    assert "[[" not in text and "MWR]]" not in text
    # D-044 amendment: the token expands to the WORDS «MWR Life» — the
    # referral link is hidden behind them via entities, not a raw URL.
    assert "https://mwrlifekz.com/Wanderlog" not in text
    assert text.count("MWR Life") >= 2  # token mention + attribution tail
    # the attribution tail survives (entities present, url hidden behind
    # the words)
    assert captured["entities"] is not None


async def test_text_path_attribution_fail_safe(
    session, session_factory
) -> None:
    """Review P1: a huge referral URL expanding the token can push the
    attribution beyond the 4096 message window — delivery must FAIL, not
    post silently without the attribution."""
    from app.services.content import (
        process_pending_publications,
        request_publication,
    )
    from app.models.content import ContentPublication
    from app.models.identity import User

    creator = User(
        email="mwr-big@example.com", locale="ru", status="active",
        mwr_ref_url="https://mwrlifekz.com/" + "w" * 460,
    )
    session.add(creator)
    await session.commit()
    await session.refresh(creator)
    channel = await make_channel(session, code="telegram_big", chat_id="@big")
    # title ~17 + body ~3980 + url ~480 → attribution lands beyond 4096
    filler = "Б" * 3963
    body = filler + "[[MWR]] " + ATTR
    item = await make_item(session, body=body,
                           external_url="https://example.com/big")
    item.created_by = creator.id
    await session.commit()
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", creator.id
    )

    class SilentBot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            raise AssertionError("non-compliant post must not be sent")

        async def send_photo(self, chat_id, photo, caption=None, **kwargs):
            raise AssertionError("text post must use send_message")

    outcome = await process_pending_publications(SilentBot(), session_factory)
    assert outcome == {"delivered": 0, "failed": 1}
    row = (
        await session.execute(
            select(ContentPublication.blocked_reason).where(
                ContentPublication.id == publication.id
            )
        )
    ).first()
    assert "attribution" in (row.blocked_reason or "")


async def test_gate_reserves_token_expansion(session) -> None:
    """Review P2: the approval-time caption gate must measure the window
    with the EXPANDED token — otherwise delivery fails forever after the
    expansion pushes the attribution past 1024."""
    channel = await make_channel(session, code="telegram_res", chat_id="@res")
    # Body: plain window check would pass (attribution within 1024), but
    # with the ~500-char expansion reserve the attribution falls outside.
    base = "Путешествия и отели. " * 45  # ~945 chars
    body = base + "[[MWR]] " + ATTR  # attribution at ~970 — inside 1024 as-is
    item = await make_item(session, body=body.rstrip(),
                           external_url="https://example.com/res")
    session.add(__import__("app.models.content", fromlist=["MediaAsset"]).MediaAsset(
        content_item_id=item.id, file_key="res.jpg", rights_status="confirmed",
    ))
    await session.commit()
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None,
        cta_text=None,
    )
    # with the reserve, the attribution (~970 + ~500) falls beyond 1024 →
    # blocked instead of a permanently-failing approval
    assert publication.status == "blocked"
    assert "attribution beyond photo caption limit" in (
        publication.blocked_reason or ""
    )
