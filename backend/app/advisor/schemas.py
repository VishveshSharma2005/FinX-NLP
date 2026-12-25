"""Request shapes shared by the chat and advisor endpoints."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field

from app.risk.affordability import Profile


class ProfileIn(BaseModel):
    monthly_savings: float | None = Field(default=None, ge=0, le=1_000_000_000)
    monthly_income: float | None = Field(default=None, ge=0, le=1_000_000_000)
    monthly_expenses: float | None = Field(default=None, ge=0, le=1_000_000_000)
    existing_emis: float = Field(default=0, ge=0, le=1_000_000_000)
    emergency_months: float | None = Field(default=None, ge=0, le=600)
    emergency_fund: float | None = Field(default=None, ge=0, le=10_000_000_000)

    def to_profile(self) -> Profile:
        def dec(value: float | None) -> Decimal | None:
            return None if value is None else Decimal(str(value))

        return Profile(
            monthly_savings=dec(self.monthly_savings),
            monthly_income=dec(self.monthly_income),
            monthly_expenses=dec(self.monthly_expenses),
            existing_emis=Decimal(str(self.existing_emis)),
            emergency_months=dec(self.emergency_months),
            emergency_fund=dec(self.emergency_fund),
        )


class LoanIn(BaseModel):
    """The loan the borrower is weighing, as they last entered it on the dashboard."""

    principal: float | None = Field(default=None, gt=0, le=1_000_000_000)
    annual_rate: float | None = Field(default=None, ge=0, le=60)
    months: int | None = Field(default=None, gt=0, le=600)
    fees: float | None = Field(default=None, ge=0, le=100_000_000)
    rate_type: str = "unknown"
