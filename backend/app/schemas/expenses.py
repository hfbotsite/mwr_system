"""Campaign expenses API schemas (MVP-010, D-013 interim)."""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class ExpenseIn(BaseModel):
    share_link_id: int
    amount: Decimal = Field(gt=0)
    currency: str = Field(pattern="^[A-Z]{3}$")
    expense_date: date
    note: str | None = Field(default=None, max_length=255)


class ExpenseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    share_link_id: int
    amount: Decimal
    currency: str
    expense_date: date
    note: str | None
