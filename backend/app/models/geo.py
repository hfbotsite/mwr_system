"""Geography module: countries reference (MVP-004).

Business rules: COUNTRY_MANAGEMENT.md (ТЗ §4.3 + D-004). The launch
geography is owner-approved (D-004): CIS + Europe + AE, TR, TH, VN, KH,
CN, IN — every seeded country starts with
``promotion_status='approved_for_promotion'``; the owner may change the
status of individual countries manually (POST/PATCH /countries,
``countries:manage``).

Statuses follow DATABASE_DESIGN §2 Geography group:
Research / Approved for Promotion / Test Market / Restricted / Disabled.
No DB CHECK constraints: validated at the schema/endpoint level with
Literal types (same QA practice as ``leads.type``, MVP-002).
"""

from sqlalchemy import Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin
from app.models.identity import BIGINT_PK

MWR_AVAILABILITY = ("available", "unavailable", "unknown")
PROMOTION_STATUSES = (
    "research",
    "approved_for_promotion",
    "test_market",
    "restricted",
    "disabled",
)
ADVERTISING_STATUSES = ("allowed", "restricted", "prohibited")


class Country(TimestampMixin, Base):
    """A country in the promotion-geography reference (ТЗ §4.3, D-004).

    ``code`` is ISO 3166-1 alpha-2, uppercase, unique. Language-aware
    product behaviour (lead routing by country etc.) is a future task —
    this table only carries the reference data and the owner-managed
    statuses.
    """

    __tablename__ = "countries"
    __table_args__ = (UniqueConstraint("code", name="uq_countries_code"),)

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    code: Mapped[str] = mapped_column(String(2), nullable=False)
    name_en: Mapped[str] = mapped_column(String(80), nullable=False)
    name_ru: Mapped[str] = mapped_column(String(80), nullable=False)
    supported_languages: Mapped[str | None] = mapped_column(
        String(60), nullable=True
    )
    mwr_availability: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown"
    )
    promotion_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="approved_for_promotion"
    )
    market_priority: Mapped[int | None] = mapped_column(Integer, nullable=True)
    legal_restrictions: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    advertising_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="allowed"
    )
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
