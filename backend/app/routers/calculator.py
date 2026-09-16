"""The EMI calculator endpoint.

Thin on purpose: it validates input and calls :mod:`app.risk.emi`. No model is
involved, so the same inputs always give the same figures.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.risk.emi import price_loan

router = APIRouter(prefix="/calculator", tags=["calculator"])


class EmiRequest(BaseModel):
    principal: float = Field(gt=0, le=1_000_000_000, description="Amount borrowed, in rupees")
    annual_rate: float = Field(ge=0, le=100, description="Annual interest rate, per cent")
    months: int = Field(gt=0, le=600, description="Tenure in months")
    fees: float = Field(default=0, ge=0, le=100_000_000)


@router.post("/emi")
def emi(request: EmiRequest) -> dict:
    result = price_loan(request.principal, request.annual_rate, request.months, request.fees)
    return result.as_dict()
