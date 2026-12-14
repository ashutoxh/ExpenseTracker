from datetime import date
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.models import AccountInstitutionType, AccountOut

HoldingKind = Literal["investment", "property", "vehicle", "asset", "loan", "debt"]


class AccountInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    last_four: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    opening_date: date | None = Field(default=None, ge=date(1900, 1, 1))
    opening_cents: int | None = Field(default=None, strict=True, ge=-(10**15), le=10**15)

    @model_validator(mode="after")
    def validate_opening(self) -> Self:
        if (self.opening_cents is None) != (self.opening_date is None):
            raise ValueError("Specify both a starting balance and its date")
        if self.opening_date and self.opening_date > date.today():
            raise ValueError("Starting balances cannot be in the future")
        return self


class AccountCreate(AccountInput):
    institution: AccountInstitutionType = "manual"
    account_type: Literal["credit_card", "checking", "cash", "savings"]


class AccountEdit(AccountInput):
    is_active: bool


class ValuationIn(BaseModel):
    as_of: date = Field(ge=date(1900, 1, 1))
    value_cents: int = Field(strict=True, ge=0, le=10**15)

    @model_validator(mode="after")
    def validate_date(self) -> Self:
        if self.as_of > date.today():
            raise ValueError("Values cannot be dated in the future")
        return self


class HoldingCreate(ValuationIn):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    kind: HoldingKind


class HoldingOut(BaseModel):
    id: int
    name: str
    kind: HoldingKind
    valuations: list[ValuationIn]


class StatementCheck(BaseModel):
    id: int
    period_start: date
    period_end: date
    opening_cents: int | None
    closing_cents: int | None
    inflow_cents: int
    outflow_cents: int
    calculated_cents: int | None
    difference_cents: int | None
    ledger_difference_cents: int | None


class AccountBalance(AccountOut):
    archived_on: date | None
    opening_date: date | None
    opening_cents: int | None
    balance_cents: int | None
    statements: list[StatementCheck]


class WorthPoint(BaseModel):
    as_of: date
    bank_cents: int
    cards_cents: int
    assets_cents: int
    debts_cents: int
    net_cents: int | None
    missing_accounts: list[str]


class PortfolioOut(BaseModel):
    accounts: list[AccountBalance]
    holdings: list[HoldingOut]
    history: list[WorthPoint]
    summary: WorthPoint
