"""Reusable identity + CRM reference-data seed (roles, permissions, grants,
funnel stages).

Single source of truth used by BOTH Alembic migrations and the test suite:

* ``seed_identity_sync(bind)``  — Core-based, works on any sync
  ``Connection``/``Session``; roles + permissions + FULL reconcile of
  ``role_permissions`` against ``ROLE_PERMISSIONS`` (extra pairs deleted,
  missing pairs inserted). Used by migration 0002 (no funnel tables yet).
* ``seed_funnel_stages_sync(bind)`` — insert-if-missing funnel stages by
  (funnel_type, code); requires the funnel_stages table (migration 0004+).
* ``seed_crm_sync(bind)``       — identity + funnel stages; used by
  migration 0004.
* ``seed_intents_sync(bind)``   — insert-if-missing five product intents
  by code (MVP-005); used by migration 0009.
* ``seed_identity(session)`` / ``seed_crm(session)`` — async wrappers for
  the test suite (commit at the end; the conftest fixtures use ``seed_crm``).

The seed is idempotent: running it repeatedly converges the DB to the
declared state.

RBAC matrix v4 (MVP-004, ROLES_AND_PERMISSIONS.md): 16 permissions across
7 roles. MVP-004 adds ``links:manage`` (share-link generation, D-015;
owner / team_manager / partner / sales_manager), ``countries:read``
(owner / team_manager) and ``countries:manage`` (owner) for the D-004
countries reference, and ``notifications:send`` (owner / team_manager)
for the notification outbox.

RBAC matrix v5 (MVP-007): adds ``roles:assign`` (owner only) — assigning
and revoking user roles from the Web Admin. Matrix changes go through
DECISION_LOG (D-021 pattern; D-024 records v5).
"""

from sqlalchemy import and_, delete, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audience import Intent
from app.models.crm import FunnelStage
from app.models.geo import Country
from app.models.identity import Permission, Role, role_permissions
from app.models.security import ConsentType

ROLES: list[dict[str, str]] = [
    {"code": "owner", "name_en": "Owner", "name_ru": "Владелец"},
    {"code": "team_manager", "name_en": "Team Manager", "name_ru": "Руководитель команды"},
    {"code": "partner", "name_en": "Partner", "name_ru": "Партнёр"},
    {
        "code": "sales_manager",
        "name_en": "Sales Manager",
        "name_ru": "Руководитель продаж",
    },
    {
        "code": "content_manager",
        "name_en": "Content Manager",
        "name_ru": "Контент-менеджер",
    },
    {"code": "analyst", "name_en": "Analyst", "name_ru": "Аналитик"},
    {"code": "viewer", "name_en": "Viewer", "name_ru": "Наблюдатель"},
]

PERMISSIONS: list[str] = [
    "roles:read",
    "users:read",
    "users:write",
    "teams:read",
    "teams:manage",
    "leads:read",
    "leads:create",
    "leads:assign",
    "leads:delete",
    "funnel:read",
    "funnel:write",
    "registrations:read",
    "registrations:verify",
    # MVP-004
    "links:manage",
    "countries:read",
    "countries:manage",
    "notifications:send",
    # MVP-007
    "roles:assign",
    # MVP-008 (Content Intelligence)
    "content:read",
    "content:manage",
    "content:publish",
    # MVP-009 (Analytics)
    "analytics:read",
    # D-079: the AI publishing pipeline (owner-only)
    "ai_pipeline:manage",
]

# RBAC matrix v7 (MVP-009). Scoping (which rows of a resource a role may
# touch) is enforced in the endpoints via app.services.access — this table
# only decides whether a role holds a permission at all.
ROLE_PERMISSIONS: dict[str, set[str]] = {
    "owner": {
        "roles:read",
        "roles:assign",
        "users:read",
        "users:write",
        "teams:read",
        "teams:manage",
        "leads:read",
        "leads:create",
        "leads:assign",
        "leads:delete",
        "funnel:read",
        "funnel:write",
        "registrations:read",
        "registrations:verify",
        "links:manage",
        "countries:read",
        "countries:manage",
        "notifications:send",
        "content:read",
        "content:manage",
        "content:publish",
        "analytics:read",
        # D-079: the AI publishing pipeline (owner-only)
        "ai_pipeline:manage",
    },
    "team_manager": {
        "roles:read",
        "users:read",
        "teams:read",
        "teams:manage",
        "leads:read",
        "leads:create",
        "leads:assign",
        "leads:delete",
        "funnel:read",
        "funnel:write",
        "registrations:read",
        "registrations:verify",
        "links:manage",
        "countries:read",
        "notifications:send",
        "analytics:read",
    },
    "partner": {
        "teams:read",
        "leads:read",
        "funnel:read",
        "funnel:write",
        "registrations:read",
        "links:manage",
    },
    "sales_manager": {
        "leads:read",
        "funnel:read",
        "funnel:write",
        "registrations:read",
        "registrations:verify",
        "links:manage",
    },
    "analyst": {"funnel:read", "teams:read", "analytics:read"},
    "viewer": {"roles:read", "teams:read"},
    "content_manager": {
        "roles:read",
        "content:read",
        "content:manage",
        "content:publish",
    },  # content:* — the Content Intelligence module (MVP-008)
}


# Canonical funnel stages (BUSINESS_REQUIREMENTS §2–§3; ТЗ §4.6–§4.7).
# Customer funnel v2 (D-074, 2026-12-12): engaged / qualified_customer /
# active_customer removed, subscriber renamed, mwr_ambassador appended —
# see migration 0032 and DECISION_LOG D-074.
FUNNEL_STAGES: list[dict[str, object]] = [
    # Customer funnel — 8 stages (§2, D-074)
    {"funnel_type": "customer", "code": "visitor", "position": 1, "name_en": "Visitor", "name_ru": "Посетитель"},
    {"funnel_type": "customer", "code": "subscriber", "position": 2, "name_en": "Channel Subscriber", "name_ru": "Подписчик канала"},
    {"funnel_type": "customer", "code": "travel_interested", "position": 3, "name_en": "Travel Interested", "name_ru": "Интерес к путешествиям"},
    {"funnel_type": "customer", "code": "membership_interested", "position": 4, "name_en": "Membership Interested", "name_ru": "Интерес к членству"},
    {"funnel_type": "customer", "code": "registration_pending", "position": 5, "name_en": "Registration Pending", "name_ru": "Регистрация ожидает"},
    {"funnel_type": "customer", "code": "registered", "position": 6, "name_en": "Registered", "name_ru": "Зарегистрирован"},
    {"funnel_type": "customer", "code": "retained_customer", "position": 7, "name_en": "Retained Customer", "name_ru": "Удержанный клиент"},
    {"funnel_type": "customer", "code": "mwr_ambassador", "position": 8, "name_en": "MWR Ambassador", "name_ru": "Амбассадор MWR"},
    # Partner funnel — 9 stages (§3)
    {"funnel_type": "partner", "code": "income_interested", "position": 1, "name_en": "Income Interested", "name_ru": "Интерес к доходу"},
    {"funnel_type": "partner", "code": "business_interested", "position": 2, "name_en": "Business Interested", "name_ru": "Интерес к бизнесу"},
    {"funnel_type": "partner", "code": "qualified_partner_lead", "position": 3, "name_en": "Qualified Partner Lead", "name_ru": "Квалифицированный лид-партнёр"},
    {"funnel_type": "partner", "code": "consultation_requested", "position": 4, "name_en": "Consultation Requested", "name_ru": "Запрос консультации"},
    {"funnel_type": "partner", "code": "business_presentation", "position": 5, "name_en": "Business Presentation", "name_ru": "Бизнес-презентация"},
    {"funnel_type": "partner", "code": "registration_pending", "position": 6, "name_en": "Registration Pending", "name_ru": "Регистрация ожидает"},
    {"funnel_type": "partner", "code": "registered_partner", "position": 7, "name_en": "Registered Partner", "name_ru": "Зарегистрированный партнёр"},
    {"funnel_type": "partner", "code": "partner_onboarding", "position": 8, "name_en": "Partner Onboarding", "name_ru": "Онбординг партнёра"},
    {"funnel_type": "partner", "code": "active_partner", "position": 9, "name_en": "Active Partner", "name_ru": "Активный партнёр"},
]


def seed_funnel_stages_sync(bind) -> None:
    """Insert-if-missing funnel stages by (funnel_type, code). No commit."""
    existing = {
        (funnel_type, code)
        for funnel_type, code in bind.execute(
            select(FunnelStage.funnel_type, FunnelStage.code)
        )
    }
    missing = [
        dict(stage) for stage in FUNNEL_STAGES
        if (stage["funnel_type"], stage["code"]) not in existing
    ]
    if missing:
        bind.execute(insert(FunnelStage), missing)


def seed_identity_sync(bind) -> None:
    """Reconcile roles/permissions/grants (no funnel stages).

    Caller owns the transaction. ``bind`` may be a ``Connection`` (Alembic
    migrations) or a sync ``Session``; only Core-level ``execute`` calls
    are used. Used directly by migration 0002, where the funnel_stages
    table does not exist yet.
    """
    # --- roles (insert-if-missing) ---
    existing_roles = {code for (code,) in bind.execute(select(Role.code))}
    missing_roles = [dict(item) for item in ROLES if item["code"] not in existing_roles]
    if missing_roles:
        bind.execute(
            insert(Role),
            [dict(item, is_system=True) for item in missing_roles],
        )

    # --- permissions (insert-if-missing) ---
    existing_permissions = {code for (code,) in bind.execute(select(Permission.code))}
    missing_permissions = [
        {"code": code} for code in PERMISSIONS if code not in existing_permissions
    ]
    if missing_permissions:
        bind.execute(insert(Permission), missing_permissions)

    # --- resolve ids (covers both freshly inserted and pre-existing rows) ---
    role_ids: dict[str, int] = {}
    for row in bind.execute(select(Role.id, Role.code)):
        role_ids[row.code] = row.id
    permission_ids: dict[str, int] = {}
    for row in bind.execute(select(Permission.id, Permission.code)):
        permission_ids[row.code] = row.id

    # --- role_permissions: full reconcile to the declared matrix ---
    desired_pairs: set[tuple[int, int]] = set()
    for role_code, perm_codes in ROLE_PERMISSIONS.items():
        role_id = role_ids.get(role_code)
        if role_id is None:
            continue
        for perm_code in perm_codes:
            permission_id = permission_ids.get(perm_code)
            if permission_id is None:
                continue
            desired_pairs.add((role_id, permission_id))

    existing_pairs: set[tuple[int, int]] = set(
        bind.execute(
            select(role_permissions.c.role_id, role_permissions.c.permission_id)
        )
    )

    stale_pairs = existing_pairs - desired_pairs
    if stale_pairs:
        # Portable tuple delete: OR of ANDed key equality (sqlite + PG).
        conditions = [
            and_(
                role_permissions.c.role_id == role_id,
                role_permissions.c.permission_id == permission_id,
            )
            for role_id, permission_id in stale_pairs
        ]
        bind.execute(delete(role_permissions).where(or_(*conditions)))

    missing_pairs = [
        {"role_id": role_id, "permission_id": permission_id}
        for role_id, permission_id in sorted(desired_pairs - existing_pairs)
    ]
    if missing_pairs:
        bind.execute(insert(role_permissions), missing_pairs)


def seed_crm_sync(bind) -> None:
    """Full CRM seed: identity data + funnel stage reference (MVP-002+).

    Used by migration 0004 and the test suite (the funnel_stages table must
    exist).
    """
    seed_identity_sync(bind)
    seed_funnel_stages_sync(bind)


async def seed_identity(session: AsyncSession) -> None:
    """Async identity-only variant (roles/permissions/matrix; commits)."""

    def _run(sync_session) -> None:
        seed_identity_sync(sync_session)

    await session.run_sync(_run)
    await session.commit()


async def seed_crm(session: AsyncSession) -> None:
    """Async full CRM variant for the test suite (commits when done)."""

    def _run(sync_session) -> None:
        seed_crm_sync(sync_session)

    await session.run_sync(_run)
    await session.commit()


# Launch geography (owner decision D-004: CIS + Europe + AE, TR, TH, VN,
# KH, CN, IN; COUNTRY_MANAGEMENT.md). Every seeded country starts as
# 'approved_for_promotion'; the owner may change statuses via
# POST/PATCH /countries. Insert-if-missing by ISO alpha-2 code.
# (name_en, name_ru) are standard ISO names (COUNTRY_MANAGEMENT, ТЗ §4.3).
COUNTRIES: list[dict[str, str]] = [
    # CIS
    {"code": "RU", "name_en": "Russia", "name_ru": "Россия"},
    {"code": "BY", "name_en": "Belarus", "name_ru": "Беларусь"},
    {"code": "KZ", "name_en": "Kazakhstan", "name_ru": "Казахстан"},
    {"code": "UZ", "name_en": "Uzbekistan", "name_ru": "Узбекистан"},
    {"code": "KG", "name_en": "Kyrgyzstan", "name_ru": "Киргизия"},
    {"code": "TJ", "name_en": "Tajikistan", "name_ru": "Таджикистан"},
    {"code": "TM", "name_en": "Turkmenistan", "name_ru": "Туркменистан"},
    {"code": "AM", "name_en": "Armenia", "name_ru": "Армения"},
    {"code": "AZ", "name_en": "Azerbaijan", "name_ru": "Азербайджан"},
    {"code": "MD", "name_en": "Moldova", "name_ru": "Молдова"},
    # Europe
    {"code": "AL", "name_en": "Albania", "name_ru": "Албания"},
    {"code": "AD", "name_en": "Andorra", "name_ru": "Андорра"},
    {"code": "AT", "name_en": "Austria", "name_ru": "Австрия"},
    {"code": "BE", "name_en": "Belgium", "name_ru": "Бельгия"},
    {"code": "BA", "name_en": "Bosnia and Herzegovina", "name_ru": "Босния и Герцеговина"},
    {"code": "BG", "name_en": "Bulgaria", "name_ru": "Болгария"},
    {"code": "HR", "name_en": "Croatia", "name_ru": "Хорватия"},
    {"code": "CY", "name_en": "Cyprus", "name_ru": "Кипр"},
    {"code": "CZ", "name_en": "Czechia", "name_ru": "Чехия"},
    {"code": "DK", "name_en": "Denmark", "name_ru": "Дания"},
    {"code": "EE", "name_en": "Estonia", "name_ru": "Эстония"},
    {"code": "FI", "name_en": "Finland", "name_ru": "Финляндия"},
    {"code": "FR", "name_en": "France", "name_ru": "Франция"},
    {"code": "DE", "name_en": "Germany", "name_ru": "Германия"},
    {"code": "GR", "name_en": "Greece", "name_ru": "Греция"},
    {"code": "HU", "name_en": "Hungary", "name_ru": "Венгрия"},
    {"code": "IS", "name_en": "Iceland", "name_ru": "Исландия"},
    {"code": "IE", "name_en": "Ireland", "name_ru": "Ирландия"},
    {"code": "IT", "name_en": "Italy", "name_ru": "Италия"},
    {"code": "LV", "name_en": "Latvia", "name_ru": "Латвия"},
    {"code": "LI", "name_en": "Liechtenstein", "name_ru": "Лихтенштейн"},
    {"code": "LT", "name_en": "Lithuania", "name_ru": "Литва"},
    {"code": "LU", "name_en": "Luxembourg", "name_ru": "Люксембург"},
    {"code": "MT", "name_en": "Malta", "name_ru": "Мальта"},
    {"code": "MC", "name_en": "Monaco", "name_ru": "Монако"},
    {"code": "ME", "name_en": "Montenegro", "name_ru": "Черногория"},
    {"code": "NL", "name_en": "Netherlands", "name_ru": "Нидерланды"},
    {"code": "MK", "name_en": "North Macedonia", "name_ru": "Северная Македония"},
    {"code": "NO", "name_en": "Norway", "name_ru": "Норвегия"},
    {"code": "PL", "name_en": "Poland", "name_ru": "Польша"},
    {"code": "PT", "name_en": "Portugal", "name_ru": "Португалия"},
    {"code": "RO", "name_en": "Romania", "name_ru": "Румыния"},
    {"code": "SM", "name_en": "San Marino", "name_ru": "Сан-Марино"},
    {"code": "RS", "name_en": "Serbia", "name_ru": "Сербия"},
    {"code": "SK", "name_en": "Slovakia", "name_ru": "Словакия"},
    {"code": "SI", "name_en": "Slovenia", "name_ru": "Словения"},
    {"code": "ES", "name_en": "Spain", "name_ru": "Испания"},
    {"code": "SE", "name_en": "Sweden", "name_ru": "Швеция"},
    {"code": "CH", "name_en": "Switzerland", "name_ru": "Швейцария"},
    {"code": "UA", "name_en": "Ukraine", "name_ru": "Украина"},
    {"code": "GB", "name_en": "United Kingdom", "name_ru": "Великобритания"},
    {"code": "VA", "name_en": "Vatican City", "name_ru": "Ватикан"},
    {"code": "TR", "name_en": "Türkiye", "name_ru": "Турция"},
    # Asia / Middle East (D-004)
    {"code": "AE", "name_en": "United Arab Emirates", "name_ru": "ОАЭ"},
    {"code": "TH", "name_en": "Thailand", "name_ru": "Таиланд"},
    {"code": "VN", "name_en": "Vietnam", "name_ru": "Вьетнам"},
    {"code": "KH", "name_en": "Cambodia", "name_ru": "Камбоджа"},
    {"code": "CN", "name_en": "China", "name_ru": "Китай"},
    {"code": "IN", "name_en": "India", "name_ru": "Индия"},
]


def seed_countries_sync(bind) -> None:
    """Insert-if-missing countries by ISO code (D-004). No commit.

    Existing rows are never updated: statuses are owner-managed data and
    must not be reset by re-running the seed / migrations.
    """
    existing = {code for (code,) in bind.execute(select(Country.code))}
    missing = [
        dict(item, promotion_status="approved_for_promotion")
        for item in COUNTRIES
        if item["code"] not in existing
    ]
    if missing:
        bind.execute(insert(Country), missing)


async def seed_countries(session: AsyncSession) -> None:
    """Async countries variant for the test suite (commits when done)."""

    def _run(sync_session) -> None:
        seed_countries_sync(sync_session)

    await session.run_sync(_run)
    await session.commit()


# The five product intents (BUSINESS_REQUIREMENTS §1, ТЗ §4.2; MVP-005).
# Exactly these five codes are the vocabulary of the IntentEngine and the
# bot's manual intent keyboard. Insert-if-missing by code.
INTENTS: list[dict[str, str]] = [
    {"code": "travel_user", "name_en": "Travel User", "name_ru": "Путешествия"},
    {
        "code": "club_membership",
        "name_en": "Club Membership",
        "name_ru": "Членство клуба",
    },
    {
        "code": "passive_income",
        "name_en": "Passive Income",
        "name_ru": "Пассивный доход",
    },
    {
        "code": "business_opportunity",
        "name_en": "Business Opportunity",
        "name_ru": "Бизнес-возможность",
    },
    {
        "code": "personal_consultation",
        "name_en": "Personal Consultation",
        "name_ru": "Личная консультация",
    },
]


def seed_intents_sync(bind) -> None:
    """Insert-if-missing intents by code (MVP-005). No commit.

    Existing rows are never updated: the codes are the fixed five-intent
    vocabulary; renames would be a DECISION_LOG matter.
    """
    existing = {code for (code,) in bind.execute(select(Intent.code))}
    missing = [dict(item) for item in INTENTS if item["code"] not in existing]
    if missing:
        bind.execute(insert(Intent), missing)


async def seed_intents(session: AsyncSession) -> None:
    """Async intents variant for the test suite (commits when done)."""

    def _run(sync_session) -> None:
        seed_intents_sync(sync_session)

    await session.run_sync(_run)
    await session.commit()


# Consent types (PRIVACY_AND_CONSENT.md §2, ТЗ §4.15; MVP-006).
# Insert-if-missing by code; exactly these two exist in the MVP.
CONSENT_TYPES: list[dict[str, str]] = [
    {
        "code": "marketing_messages",
        "name_en": "Marketing messages",
        "name_ru": "Маркетинговые сообщения",
    },
    {
        "code": "data_processing",
        "name_en": "Data processing",
        "name_ru": "Обработка персональных данных",
    },
]


def seed_consent_types_sync(bind) -> None:
    """Insert-if-missing consent types by code (MVP-006). No commit.

    Existing rows are never updated: the codes are the fixed consent
    vocabulary; renames would be a DECISION_LOG matter.
    """
    existing = {code for (code,) in bind.execute(select(ConsentType.code))}
    missing = [
        dict(item) for item in CONSENT_TYPES if item["code"] not in existing
    ]
    if missing:
        bind.execute(insert(ConsentType), missing)


async def seed_consent_types(session: AsyncSession) -> None:
    """Async consent types variant for the test suite (commits when done)."""

    def _run(sync_session) -> None:
        seed_consent_types_sync(sync_session)

    await session.run_sync(_run)
    await session.commit()


# Rest-of-world countries (owner request 29.11.2026: complete the registry
# beyond the D-004 launch geography). Status "research" — NOT approved for
# promotion; the owner promotes countries explicitly. Auto-generated from
# Natural Earth + hand-checked Russian names.
WORLD_COUNTRIES_EXTRA: list[dict[str, str]] = [
    {"code": "AF", "name_en": "Afghanistan", "name_ru": "Афганистан"},
    {"code": "AO", "name_en": "Angola", "name_ru": "Ангола"},
    {"code": "AR", "name_en": "Argentina", "name_ru": "Аргентина"},
    {"code": "AU", "name_en": "Australia", "name_ru": "Австралия"},
    {"code": "BD", "name_en": "Bangladesh", "name_ru": "Бангладеш"},
    {"code": "BF", "name_en": "Burkina Faso", "name_ru": "Буркина-Фасо"},
    {"code": "BI", "name_en": "Burundi", "name_ru": "Бурунди"},
    {"code": "BJ", "name_en": "Benin", "name_ru": "Бенин"},
    {"code": "BN", "name_en": "Brunei", "name_ru": "Бруней"},
    {"code": "BO", "name_en": "Bolivia", "name_ru": "Боливия"},
    {"code": "BR", "name_en": "Brazil", "name_ru": "Бразилия"},
    {"code": "BS", "name_en": "Bahamas", "name_ru": "Багамы"},
    {"code": "BT", "name_en": "Bhutan", "name_ru": "Бутан"},
    {"code": "BW", "name_en": "Botswana", "name_ru": "Ботсвана"},
    {"code": "BZ", "name_en": "Belize", "name_ru": "Белиз"},
    {"code": "CA", "name_en": "Canada", "name_ru": "Канада"},
    {"code": "CD", "name_en": "Dem. Rep. Congo", "name_ru": "ДР Конго"},
    {"code": "CF", "name_en": "Central African Rep.", "name_ru": "Центральноафриканская Республика"},
    {"code": "CG", "name_en": "Congo", "name_ru": "Республика Конго"},
    {"code": "CI", "name_en": "Côte d'Ivoire", "name_ru": "Кот-д’Ивуар"},
    {"code": "CL", "name_en": "Chile", "name_ru": "Чили"},
    {"code": "CM", "name_en": "Cameroon", "name_ru": "Камерун"},
    {"code": "CO", "name_en": "Colombia", "name_ru": "Колумбия"},
    {"code": "CR", "name_en": "Costa Rica", "name_ru": "Коста-Рика"},
    {"code": "CU", "name_en": "Cuba", "name_ru": "Куба"},
    {"code": "DJ", "name_en": "Djibouti", "name_ru": "Джибути"},
    {"code": "DO", "name_en": "Dominican Rep.", "name_ru": "Доминиканская Республика"},
    {"code": "DZ", "name_en": "Algeria", "name_ru": "Алжир"},
    {"code": "EC", "name_en": "Ecuador", "name_ru": "Эквадор"},
    {"code": "EG", "name_en": "Egypt", "name_ru": "Египет"},
    {"code": "EH", "name_en": "W. Sahara", "name_ru": "Западная Сахара"},
    {"code": "ER", "name_en": "Eritrea", "name_ru": "Эритрея"},
    {"code": "ET", "name_en": "Ethiopia", "name_ru": "Эфиопия"},
    {"code": "FJ", "name_en": "Fiji", "name_ru": "Фиджи"},
    {"code": "FK", "name_en": "Falkland Is.", "name_ru": "Фолклендские острова"},
    {"code": "GA", "name_en": "Gabon", "name_ru": "Габон"},
    {"code": "GE", "name_en": "Georgia", "name_ru": "Грузия"},
    {"code": "GH", "name_en": "Ghana", "name_ru": "Гана"},
    {"code": "GL", "name_en": "Greenland", "name_ru": "Гренландия"},
    {"code": "GM", "name_en": "Gambia", "name_ru": "Гамбия"},
    {"code": "GN", "name_en": "Guinea", "name_ru": "Гвинея"},
    {"code": "GQ", "name_en": "Eq. Guinea", "name_ru": "Экваториальная Гвинея"},
    {"code": "GT", "name_en": "Guatemala", "name_ru": "Гватемала"},
    {"code": "GW", "name_en": "Guinea-Bissau", "name_ru": "Гвинея-Бисау"},
    {"code": "GY", "name_en": "Guyana", "name_ru": "Гайана"},
    {"code": "HN", "name_en": "Honduras", "name_ru": "Гондурас"},
    {"code": "HT", "name_en": "Haiti", "name_ru": "Гаити"},
    {"code": "ID", "name_en": "Indonesia", "name_ru": "Индонезия"},
    {"code": "IL", "name_en": "Israel", "name_ru": "Израиль"},
    {"code": "IQ", "name_en": "Iraq", "name_ru": "Ирак"},
    {"code": "IR", "name_en": "Iran", "name_ru": "Иран"},
    {"code": "JM", "name_en": "Jamaica", "name_ru": "Ямайка"},
    {"code": "JO", "name_en": "Jordan", "name_ru": "Иордания"},
    {"code": "JP", "name_en": "Japan", "name_ru": "Япония"},
    {"code": "KE", "name_en": "Kenya", "name_ru": "Кения"},
    {"code": "KP", "name_en": "North Korea", "name_ru": "КНДР"},
    {"code": "KR", "name_en": "South Korea", "name_ru": "Южная Корея"},
    {"code": "KW", "name_en": "Kuwait", "name_ru": "Кувейт"},
    {"code": "LA", "name_en": "Laos", "name_ru": "Лаос"},
    {"code": "LB", "name_en": "Lebanon", "name_ru": "Ливан"},
    {"code": "LK", "name_en": "Sri Lanka", "name_ru": "Шри-Ланка"},
    {"code": "LR", "name_en": "Liberia", "name_ru": "Либерия"},
    {"code": "LS", "name_en": "Lesotho", "name_ru": "Лесото"},
    {"code": "LY", "name_en": "Libya", "name_ru": "Либия"},
    {"code": "MA", "name_en": "Morocco", "name_ru": "Марокко"},
    {"code": "MG", "name_en": "Madagascar", "name_ru": "Мадагаскар"},
    {"code": "ML", "name_en": "Mali", "name_ru": "Мали"},
    {"code": "MM", "name_en": "Myanmar", "name_ru": "Мьянма"},
    {"code": "MN", "name_en": "Mongolia", "name_ru": "Монголия"},
    {"code": "MR", "name_en": "Mauritania", "name_ru": "Мавритания"},
    {"code": "MW", "name_en": "Malawi", "name_ru": "Малави"},
    {"code": "MX", "name_en": "Mexico", "name_ru": "Мексика"},
    {"code": "MY", "name_en": "Malaysia", "name_ru": "Малайзия"},
    {"code": "MZ", "name_en": "Mozambique", "name_ru": "Мозамбик"},
    {"code": "NA", "name_en": "Namibia", "name_ru": "Намибия"},
    {"code": "NC", "name_en": "New Caledonia", "name_ru": "Новая Каледония"},
    {"code": "NE", "name_en": "Niger", "name_ru": "Нигер"},
    {"code": "NG", "name_en": "Nigeria", "name_ru": "Нигерия"},
    {"code": "NI", "name_en": "Nicaragua", "name_ru": "Никарагуа"},
    {"code": "NP", "name_en": "Nepal", "name_ru": "Непал"},
    {"code": "NZ", "name_en": "New Zealand", "name_ru": "Новая Зеландия"},
    {"code": "OM", "name_en": "Oman", "name_ru": "Оман"},
    {"code": "PA", "name_en": "Panama", "name_ru": "Панама"},
    {"code": "PE", "name_en": "Peru", "name_ru": "Перу"},
    {"code": "PG", "name_en": "Papua New Guinea", "name_ru": "Папуа — Новая Гвинея"},
    {"code": "PH", "name_en": "Philippines", "name_ru": "Филиппины"},
    {"code": "PK", "name_en": "Pakistan", "name_ru": "Пакистан"},
    {"code": "PR", "name_en": "Puerto Rico", "name_ru": "Пуэрто-Рико"},
    {"code": "PS", "name_en": "Palestine", "name_ru": "Палестина"},
    {"code": "PY", "name_en": "Paraguay", "name_ru": "Парагвай"},
    {"code": "QA", "name_en": "Qatar", "name_ru": "Катар"},
    {"code": "RW", "name_en": "Rwanda", "name_ru": "Руанда"},
    {"code": "SA", "name_en": "Saudi Arabia", "name_ru": "Саудовская Аравия"},
    {"code": "SB", "name_en": "Solomon Is.", "name_ru": "Соломоновы Острова"},
    {"code": "SD", "name_en": "Sudan", "name_ru": "Судан"},
    {"code": "SL", "name_en": "Sierra Leone", "name_ru": "Сьерра-Леоне"},
    {"code": "SN", "name_en": "Senegal", "name_ru": "Сенегал"},
    {"code": "SO", "name_en": "Somalia", "name_ru": "Сомали"},
    {"code": "SR", "name_en": "Suriname", "name_ru": "Суринам"},
    {"code": "SS", "name_en": "S. Sudan", "name_ru": "Южный Судан"},
    {"code": "SV", "name_en": "El Salvador", "name_ru": "Сальвадор"},
    {"code": "SY", "name_en": "Syria", "name_ru": "Сирия"},
    {"code": "SZ", "name_en": "eSwatini", "name_ru": "Эсватини"},
    {"code": "TD", "name_en": "Chad", "name_ru": "Чад"},
    {"code": "TF", "name_en": "Fr. S. Antarctic Lands", "name_ru": "Французские южные территории"},
    {"code": "TG", "name_en": "Togo", "name_ru": "Того"},
    {"code": "TL", "name_en": "Timor-Leste", "name_ru": "Восточный Тимор"},
    {"code": "TN", "name_en": "Tunisia", "name_ru": "Тунис"},
    {"code": "TT", "name_en": "Trinidad and Tobago", "name_ru": "Тринидад и Тобаго"},
    {"code": "TW", "name_en": "Taiwan", "name_ru": "Тайвань"},
    {"code": "TZ", "name_en": "Tanzania", "name_ru": "Танзания"},
    {"code": "UG", "name_en": "Uganda", "name_ru": "Уганда"},
    {"code": "US", "name_en": "United States of America", "name_ru": "США"},
    {"code": "UY", "name_en": "Uruguay", "name_ru": "Уругвай"},
    {"code": "VE", "name_en": "Venezuela", "name_ru": "Венесуэла"},
    {"code": "VU", "name_en": "Vanuatu", "name_ru": "Вануату"},
    {"code": "XK", "name_en": "Kosovo", "name_ru": "Косово"},
    {"code": "YE", "name_en": "Yemen", "name_ru": "Йемен"},
    {"code": "ZA", "name_en": "South Africa", "name_ru": "ЮАР"},
    {"code": "ZM", "name_en": "Zambia", "name_ru": "Замбия"},
    {"code": "ZW", "name_en": "Zimbabwe", "name_ru": "Зимбабве"},
]


def seed_world_countries_sync(bind) -> None:
    """Insert-if-missing the rest-of-world countries (status "research").

    Same rule as seed_countries_sync: existing rows are never touched."""
    existing = {code for (code,) in bind.execute(select(Country.code))}
    missing = [
        dict(item, promotion_status="research", mwr_availability="unknown")
        for item in WORLD_COUNTRIES_EXTRA
        if item["code"] not in existing
    ]
    if missing:
        bind.execute(insert(Country), missing)
