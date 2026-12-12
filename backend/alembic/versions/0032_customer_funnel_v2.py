"""customer funnel v2 (D-074): drop engaged/qualified/active stages,
rename subscriber, append mwr_ambassador after retained_customer

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-12

Stage history (user_funnel_stage_history.stage_code) is a plain string
with no FK, so removing reference rows never breaks append-only history:
existing records keep their original codes (facts are not rewritten).
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import delete, select, update

from app.models.crm import FunnelStage

revision: str = "0032"
down_revision: Union[str, None] = "0031"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (code, position, name_en, name_ru) — the v2 customer catalog; positions
# are re-applied after removal/insertion so the order matches seed.py.
_V2 = [
    ("visitor", 1, "Visitor", "Посетитель"),
    ("subscriber", 2, "Channel Subscriber", "Подписчик канала"),
    ("travel_interested", 3, "Travel Interested", "Интерес к путешествиям"),
    ("membership_interested", 4, "Membership Interested", "Интерес к членству"),
    ("registration_pending", 5, "Registration Pending", "Регистрация ожидает"),
    ("registered", 6, "Registered", "Зарегистрирован"),
    ("retained_customer", 7, "Retained Customer", "Удержанный клиент"),
    ("mwr_ambassador", 8, "MWR Ambassador", "Амбассадор MWR"),
]

_V1 = [
    ("visitor", 1, "Visitor", "Посетитель"),
    ("subscriber", 2, "Subscriber", "Подписчик"),
    ("engaged", 3, "Engaged", "Вовлечён"),
    ("travel_interested", 4, "Travel Interested", "Интерес к путешествиям"),
    ("membership_interested", 5, "Membership Interested", "Интерес к членству"),
    ("qualified_customer", 6, "Qualified Customer", "Квалифицированный клиент"),
    ("registration_pending", 7, "Registration Pending", "Регистрация ожидает"),
    ("registered", 8, "Registered", "Зарегистрирован"),
    ("active_customer", 9, "Active Customer", "Активный клиент"),
    ("retained_customer", 10, "Retained Customer", "Удержанный клиент"),
]


def _apply(bind, catalog: list[tuple[str, int, str, str]]) -> None:
    """Set every customer stage to the given catalog state (positions,
    names); rows in the catalog exist, rows outside it do not."""
    codes = {code for code, *_ in catalog}
    bind.execute(
        delete(FunnelStage).where(
            FunnelStage.funnel_type == "customer",
            FunnelStage.code.not_in(codes),
        )
    )
    for code, position, name_en, name_ru in catalog:
        bind.execute(
            update(FunnelStage)
            .where(
                FunnelStage.funnel_type == "customer",
                FunnelStage.code == code,
            )
            .values(position=position, name_en=name_en, name_ru=name_ru)
        )
    missing = [
        (code, position, name_en, name_ru)
        for code, position, name_en, name_ru in catalog
        if bind.execute(
            select(FunnelStage.id).where(
                FunnelStage.funnel_type == "customer",
                FunnelStage.code == code,
            )
        ).scalar_one_or_none()
        is None
    ]
    if missing:
        bind.execute(
            FunnelStage.__table__.insert(),
            [
                {
                    "funnel_type": "customer",
                    "code": code,
                    "position": position,
                    "name_en": name_en,
                    "name_ru": name_ru,
                }
                for code, position, name_en, name_ru in missing
            ],
        )


def upgrade() -> None:
    _apply(op.get_bind(), _V2)


def downgrade() -> None:
    _apply(op.get_bind(), _V1)
