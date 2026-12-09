"""D-055 (owner decision 08.12.2026): «Мой профиль» in the bot."""

from sqlalchemy import select

from app.bot import services
from app.models.marketing import ShareLink, TouchEvent


async def _bot_user(session, tag: int):
    result = await services.handle_start(
        session, telegram_user_id=510000 + tag, language_code="ru"
    )
    return result.user


async def test_plain_user_profile_without_partner_block(session) -> None:
    user = await _bot_user(session, 1)
    await services.record_menu_intent(session, user.id, "club_membership")

    profile = await services.build_profile(session, user.id)
    lines = services.profile_lines(profile)

    assert profile.partner is None, "no links and no team — no partner block"
    joined = "\n".join(lines)
    assert "Ваш профиль" in joined
    assert "Страна: не выбрана" in joined
    assert "Членство: вы ещё не регистрировались" in joined
    assert "Членство клуба" in joined
    assert "Для партнёра" not in joined
    assert "нажмите «Специальные цены»" in joined, "a hint for the next step"


async def test_membership_statuses_have_plain_words(session) -> None:
    user = await _bot_user(session, 2)
    profile = await services.build_profile(session, user.id)
    for status, expected in (
        ("awaiting_confirmation", "регистрация на проверке"),
        ("registration_confirmed", "вы зарегистрированы"),
        ("active_membership_confirmed", "вы активный член"),
        ("rejected", "регистрация не подтверждена"),
    ):
        profile.membership = status
        assert f"Членство: {expected}" in services.profile_lines(profile)
    profile.locale = "en"
    profile.membership = "active_membership_confirmed"
    assert "Membership: you are an active member" in services.profile_lines(profile)


async def test_partner_block_and_consultation(session) -> None:
    user = await _bot_user(session, 3)
    other = await _bot_user(session, 4)
    session.add(ShareLink(
        code="d055link", source="partner", referrer_type="partner",
        referrer_user_id=user.id, is_active=True,
    ))
    await session.commit()
    link_id = (await session.execute(
        select(ShareLink.id).where(ShareLink.code == "d055link")
    )).scalar_one()
    session.add_all([
        TouchEvent(share_link_id=link_id, telegram_user_id=1, raw_payload="s"),
        TouchEvent(share_link_id=link_id, telegram_user_id=2, raw_payload="s"),
        TouchEvent(share_link_id=link_id, user_id=other.id, raw_payload="s"),
    ])
    await session.commit()
    await services.request_consultation(session, user.id)

    profile = await services.build_profile(session, user.id)
    assert profile.partner is not None
    assert profile.partner.link_url.endswith("?start=d055link")
    assert (profile.partner.touches, profile.partner.contacts) == (3, 1)
    assert profile.consultation_open is True
    joined = "\n".join(services.profile_lines(profile))
    assert "Для партнёра" in joined
    assert "?start=d055link" in joined
    assert "Переходов по ссылке: 3, оставили контакт: 1" in joined
    assert "Ссылка MWR Life: не задана" in joined
    assert "заявка принята" in joined
