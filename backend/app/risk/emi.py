"""EMI and true-cost arithmetic. Deterministic Python, no model involved.

Every rupee figure FinX shows comes from here or from a clause quoted verbatim.
A language model is never asked for a number, because a model that is wrong
about a rate is wrong in a way that looks exactly like being right.

Money is handled as Decimal and rounded once, at the end. Floats accumulate
error over 240 monthly instalments, and a home loan schedule is 240 rows long.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, getcontext

getcontext().prec = 28

RUPEE = Decimal("1")


def _money(value: Decimal) -> Decimal:
    return value.quantize(RUPEE, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class EmiResult:
    """One loan, priced."""

    principal: Decimal
    annual_rate: Decimal
    months: int
    emi: Decimal
    total_payable: Decimal
    total_interest: Decimal
    fees: Decimal
    total_cost: Decimal

    def as_dict(self) -> dict[str, float | int]:
        return {
            "principal": float(self.principal),
            "annual_rate": float(self.annual_rate),
            "months": self.months,
            "emi": float(self.emi),
            "total_payable": float(self.total_payable),
            "total_interest": float(self.total_interest),
            "fees": float(self.fees),
            "total_cost": float(self.total_cost),
        }


def monthly_emi(principal: Decimal, annual_rate: Decimal, months: int) -> Decimal:
    """The standard reducing-balance instalment.

        EMI = P x r x (1+r)^n / ((1+r)^n - 1)

    A zero rate is not a special case anyone writes into a loan, but it is a
    special case in the formula: the denominator becomes zero, so it is handled
    rather than allowed to raise.
    """
    if principal <= 0 or months <= 0:
        raise ValueError("principal and months must both be positive")
    if annual_rate < 0:
        raise ValueError("the interest rate cannot be negative")

    if annual_rate == 0:
        return _money(principal / Decimal(months))

    rate = annual_rate / Decimal(1200)
    growth = (Decimal(1) + rate) ** months
    return _money(principal * rate * growth / (growth - Decimal(1)))


def price_loan(
    principal: Decimal | float | str,
    annual_rate: Decimal | float | str,
    months: int,
    fees: Decimal | float | str = 0,
) -> EmiResult:
    """Instalment, total interest, and the true cost including fees.

    ``fees`` is what the borrower pays on top of the loan -- processing,
    documentation, insurance financed into the amount. Headline rate comparisons
    ignore these, which is exactly how a cheaper-looking loan ends up costing
    more.
    """
    principal_amount = Decimal(str(principal))
    rate = Decimal(str(annual_rate))
    fee_amount = Decimal(str(fees))

    emi = monthly_emi(principal_amount, rate, months)
    total_payable = _money(emi * Decimal(months))

    return EmiResult(
        principal=_money(principal_amount),
        annual_rate=rate,
        months=months,
        emi=emi,
        total_payable=total_payable,
        total_interest=_money(total_payable - principal_amount),
        fees=_money(fee_amount),
        total_cost=_money(total_payable + fee_amount),
    )
