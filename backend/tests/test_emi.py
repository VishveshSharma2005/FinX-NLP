"""EMI arithmetic, checked against the figure printed in the sample agreement."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.risk.emi import monthly_emi, price_loan


def test_the_sample_agreements_own_emi_is_priced_above_its_stated_rate() -> None:
    """Rs 50,00,000 over 240 months at the 8.35% of clause 3.1 gives Rs 42,918.

    Schedule I of the agreement prints Rs 43,391, which is the instalment for
    8.50% -- fifteen basis points above the rate the contract states. That is
    Rs 473 a month, or Rs 1,13,520 over the tenure, and it is exactly the kind
    of discrepancy between a document's own numbers that FinX exists to catch.
    Pinned here so the arithmetic is not quietly bent to match the document.
    """
    assert monthly_emi(Decimal("5000000"), Decimal("8.35"), 240) == Decimal("42918")
    assert monthly_emi(Decimal("5000000"), Decimal("8.50"), 240) == Decimal("43391")


def test_a_higher_rate_costs_more_each_month() -> None:
    low = monthly_emi(Decimal("5000000"), Decimal("8.35"), 240)
    high = monthly_emi(Decimal("5000000"), Decimal("8.60"), 240)
    assert high > low


def test_a_longer_tenure_lowers_the_instalment_and_raises_the_interest() -> None:
    short = price_loan(5000000, 8.35, 120)
    long = price_loan(5000000, 8.35, 240)
    assert long.emi < short.emi
    assert long.total_interest > short.total_interest


def test_fees_are_added_to_the_true_cost_but_not_to_the_instalment() -> None:
    without = price_loan(5000000, 8.35, 240)
    with_fees = price_loan(5000000, 8.35, 240, fees=233000)
    assert with_fees.emi == without.emi
    assert with_fees.total_cost - without.total_cost == Decimal("233000")


def test_a_zero_rate_repays_the_principal_evenly() -> None:
    assert monthly_emi(Decimal("120000"), Decimal("0"), 12) == Decimal("10000")


@pytest.mark.parametrize(
    ("principal", "rate", "months"),
    [(0, 8, 12), (-1, 8, 12), (100, 8, 0), (100, -1, 12)],
)
def test_impossible_loans_are_refused(principal, rate, months) -> None:
    with pytest.raises(ValueError):
        monthly_emi(Decimal(str(principal)), Decimal(str(rate)), months)


def test_the_calculation_is_deterministic() -> None:
    assert price_loan(5000000, 8.35, 240, 43000) == price_loan(5000000, 8.35, 240, 43000)
