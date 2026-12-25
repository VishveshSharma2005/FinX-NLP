"""Can this borrower carry this loan? Deterministic Python, no model involved.

The chat can quote what an agreement charges; it cannot say whether a Rs 10
lakh loan fits a household that saves Rs 40,000 a month. That is arithmetic on
the borrower's own figures, and like every other figure in FinX it is computed
here and only ever narrated by a model.

The thresholds are rules of thumb that Indian lenders and planners commonly
use, not regulation, and every point this module writes says which rule it
applied so a borrower can disagree with it:

* **EMI as a share of monthly savings.** Up to 40% leaves real room; up to 60%
  is workable; up to 85% leaves almost nothing for a bad month; beyond that the
  loan does not fit.
* **Fixed obligations to income (FOIR).** Lenders typically want all EMIs under
  about 50-60% of take-home income.
* **Emergency reserve.** Six months of outgoings is the usual cushion; under
  three is thin once an EMI is added.
* **Rate stress.** A floating rate can rise; the EMI is re-priced 2 percentage
  points higher to show what that does.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, Decimal

from app.risk.emi import _money, monthly_emi, price_loan

STRESS_RATE_POINTS = Decimal("2")

# Share of monthly savings the EMI takes, as a percentage.
SHARE_COMFORTABLE = Decimal("40")
SHARE_MANAGEABLE = Decimal("60")
SHARE_STRETCHED = Decimal("85")

# Fixed obligations (all EMIs) to take-home income, as a percentage.
FOIR_COMFORTABLE = Decimal("40")
FOIR_MANAGEABLE = Decimal("50")
FOIR_STRETCHED = Decimal("60")

RESERVE_GOOD_MONTHS = Decimal("6")
RESERVE_THIN_MONTHS = Decimal("3")

LEVELS = ("comfortable", "manageable", "stretched", "unaffordable")

VERDICT_TEXT = {
    "comfortable": "This loan fits comfortably within your finances.",
    "manageable": "You can manage this loan, with some care.",
    "stretched": "This loan would stretch your finances.",
    "unaffordable": "This loan does not fit your finances as they stand.",
    "unknown": "FinX needs a few more of your figures to judge whether this loan fits.",
}


def inr(value: Decimal | float | int) -> str:
    """Rupees with Indian digit grouping: 1000000 -> '₹10,00,000'."""
    amount = int(_money(Decimal(str(value))))
    sign = "-" if amount < 0 else ""
    digits = str(abs(amount))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups) + "," + tail
    return f"{sign}₹{digits}"


def pct(value: Decimal) -> str:
    """A percentage to whole numbers, which is all a rule of thumb deserves."""
    return f"{int(value.quantize(Decimal('1')))}%"


@dataclass(frozen=True)
class Profile:
    """The borrower's own figures, all optional. Monthly amounts in rupees.

    ``monthly_savings`` is what is left each month after living costs and any
    existing EMIs. When it is not given it is derived from income less expenses
    less existing EMIs, if those are.
    """

    monthly_savings: Decimal | None = None
    monthly_income: Decimal | None = None
    monthly_expenses: Decimal | None = None
    existing_emis: Decimal = Decimal("0")
    emergency_months: Decimal | None = None
    emergency_fund: Decimal | None = None

    @property
    def savings(self) -> Decimal | None:
        if self.monthly_savings is not None:
            return self.monthly_savings
        if self.monthly_income is not None and self.monthly_expenses is not None:
            return self.monthly_income - self.monthly_expenses - self.existing_emis
        return None


@dataclass(frozen=True)
class Point:
    """One reason behind the verdict. ``tone`` is good, warn, bad or info."""

    tone: str
    text: str


@dataclass(frozen=True)
class PrepaymentPlan:
    extra_per_month: Decimal
    months_to_close: int
    months_saved: int
    interest_saved: Decimal


@dataclass
class Affordability:
    principal: Decimal
    annual_rate: Decimal
    months: int
    fees: Decimal
    emi: Decimal
    total_interest: Decimal
    total_cost: Decimal
    savings: Decimal | None
    share_of_savings: Decimal | None
    left_after_emi: Decimal | None
    foir: Decimal | None
    stress_rate: Decimal
    stress_emi: Decimal
    stress_share: Decimal | None
    reserve_months: Decimal | None
    reserve_basis: str
    level: str
    verdict: str
    points: list[Point] = field(default_factory=list)
    plan: PrepaymentPlan | None = None

    def as_dict(self) -> dict:
        def num(value):
            return None if value is None else float(value)

        return {
            "principal": num(self.principal),
            "annual_rate": num(self.annual_rate),
            "months": self.months,
            "fees": num(self.fees),
            "emi": num(self.emi),
            "total_interest": num(self.total_interest),
            "total_cost": num(self.total_cost),
            "savings": num(self.savings),
            "share_of_savings": num(self.share_of_savings),
            "left_after_emi": num(self.left_after_emi),
            "foir": num(self.foir),
            "stress_rate": num(self.stress_rate),
            "stress_emi": num(self.stress_emi),
            "stress_share": num(self.stress_share),
            "reserve_months": num(self.reserve_months),
            "reserve_basis": self.reserve_basis,
            "level": self.level,
            "verdict": self.verdict,
            "points": [{"tone": p.tone, "text": p.text} for p in self.points],
            "plan": None
            if self.plan is None
            else {
                "extra_per_month": num(self.plan.extra_per_month),
                "months_to_close": self.plan.months_to_close,
                "months_saved": self.plan.months_saved,
                "interest_saved": num(self.plan.interest_saved),
            },
        }


def outstanding_after(principal: Decimal, annual_rate: Decimal, months: int, paid: int) -> Decimal:
    """Principal still owed after ``paid`` regular instalments."""
    emi = monthly_emi(principal, annual_rate, months)
    rate = annual_rate / Decimal(1200)
    balance = principal
    for _ in range(min(paid, months)):
        balance = balance + balance * rate - emi
        if balance <= 0:
            return Decimal("0")
    return _money(balance)


def prepayment_plan(
    principal: Decimal, annual_rate: Decimal, months: int, extra: Decimal
) -> PrepaymentPlan:
    """What paying ``extra`` on top of every EMI does to the loan.

    Simulated month by month on the reducing balance, because the closed-form
    shortcuts assume a whole number of months and the last one never is.
    """
    emi = monthly_emi(principal, annual_rate, months)
    rate = annual_rate / Decimal(1200)
    scheduled_interest = emi * months - principal

    balance, interest_paid, month = principal, Decimal("0"), 0
    while balance > 0 and month < months:
        month += 1
        interest = balance * rate
        interest_paid += interest
        balance = balance + interest - emi - extra

    return PrepaymentPlan(
        extra_per_month=_money(extra),
        months_to_close=month,
        months_saved=months - month,
        interest_saved=_money(max(Decimal("0"), scheduled_interest - interest_paid)),
    )


def _worse(a: str, b: str) -> str:
    return a if LEVELS.index(a) >= LEVELS.index(b) else b


def _share_level(share: Decimal) -> str:
    if share <= SHARE_COMFORTABLE:
        return "comfortable"
    if share <= SHARE_MANAGEABLE:
        return "manageable"
    if share <= SHARE_STRETCHED:
        return "stretched"
    return "unaffordable"


def _foir_level(foir: Decimal) -> str:
    if foir <= FOIR_COMFORTABLE:
        return "comfortable"
    if foir <= FOIR_MANAGEABLE:
        return "manageable"
    if foir <= FOIR_STRETCHED:
        return "stretched"
    return "unaffordable"


def assess(
    principal: Decimal | float | str,
    annual_rate: Decimal | float | str,
    months: int,
    profile: Profile,
    *,
    fees: Decimal | float | str = 0,
    rate_type: str = "unknown",
) -> Affordability:
    """Price the loan against the borrower's figures and give a verdict with reasons."""
    priced = price_loan(principal, annual_rate, months, fees)
    rate = priced.annual_rate
    emi = priced.emi
    points: list[Point] = []

    savings = profile.savings
    share = left = None
    level: str | None = None

    if savings is not None and savings > 0:
        share = emi * 100 / savings
        left = savings - emi
        level = _share_level(share)
        if left < 0:
            points.append(
                Point(
                    "bad",
                    f"The EMI of {inr(emi)} is more than the {inr(savings)} you save each "
                    f"month, a shortfall of {inr(-left)} every month.",
                )
            )
        else:
            tone = {"comfortable": "good", "manageable": "info"}.get(level, "warn")
            points.append(
                Point(
                    tone,
                    f"The EMI of {inr(emi)} takes {pct(share)} of the {inr(savings)} you save "
                    f"each month, leaving {inr(left)} a month to spare.",
                )
            )
    elif savings is not None:
        level = "unaffordable"
        points.append(
            Point(
                "bad",
                f"Your figures leave no monthly savings, so an EMI of {inr(emi)} has nothing "
                "to come from.",
            )
        )

    foir = None
    if profile.monthly_income and profile.monthly_income > 0:
        foir = (profile.existing_emis + emi) * 100 / profile.monthly_income
        foir_level = _foir_level(foir)
        level = foir_level if level is None else _worse(level, foir_level)
        existing = (
            f" together with your existing EMIs of {inr(profile.existing_emis)}"
            if profile.existing_emis
            else ""
        )
        tone = {"comfortable": "good", "manageable": "info"}.get(foir_level, "warn")
        if foir_level == "unaffordable":
            tone = "bad"
        points.append(
            Point(
                tone,
                f"This EMI{existing} would be {pct(foir)} of your {inr(profile.monthly_income)} "
                "monthly income; lenders usually want all EMIs under 50% to 60% of income.",
            )
        )

    # The reserve: in months of outgoings once the EMI is one of them.
    reserve = None
    basis = ""
    if profile.emergency_fund is not None and profile.monthly_expenses is not None:
        outgoings = profile.monthly_expenses + profile.existing_emis + emi
        reserve = (profile.emergency_fund / outgoings).quantize(Decimal("0.1"), ROUND_FLOOR)
        basis = "months of your expenses plus this EMI"
    elif profile.emergency_fund is not None:
        reserve = (profile.emergency_fund / emi).quantize(Decimal("0.1"), ROUND_FLOOR)
        basis = "months of this EMI"
    elif profile.emergency_months is not None:
        reserve = profile.emergency_months
        basis = "months, as you described it"

    if reserve is not None:
        months_text = f"{reserve.normalize():f}"
        if reserve >= RESERVE_GOOD_MONTHS:
            points.append(
                Point(
                    "good",
                    f"Your emergency reserve covers {months_text} {basis}, above the six "
                    "months usually recommended, so a lost month of income would not put an "
                    "EMI at risk.",
                )
            )
        elif reserve >= RESERVE_THIN_MONTHS:
            points.append(
                Point(
                    "warn",
                    f"Your emergency reserve covers {months_text} {basis}; six months is the "
                    "usual cushion, so build it up before or soon after taking the loan.",
                )
            )
        else:
            points.append(
                Point(
                    "bad",
                    f"Your emergency reserve covers only {months_text} {basis}; a missed month "
                    "of income could mean a missed EMI, which brings penal charges and a "
                    "credit score hit.",
                )
            )
            if level is not None:
                level = LEVELS[min(LEVELS.index(level) + 1, len(LEVELS) - 1)]

    stress_rate = rate + STRESS_RATE_POINTS
    stress_emi = monthly_emi(priced.principal, stress_rate, months)
    stress_share = stress_emi * 100 / savings if savings and savings > 0 else None
    if rate_type != "fixed":
        rise = stress_emi - emi
        if (
            stress_share is not None
            and stress_share > SHARE_STRETCHED
            and (share is not None and share <= SHARE_STRETCHED)
        ):
            points.append(
                Point(
                    "warn",
                    f"If the rate rose to {stress_rate.normalize():f}%, the EMI would be "
                    f"{inr(stress_emi)}, {pct(stress_share)} of your savings; a floating rate "
                    "could push this loan out of reach.",
                )
            )
        else:
            points.append(
                Point(
                    "info",
                    f"If the rate rose by 2 points to {stress_rate.normalize():f}%, the EMI would "
                    f"rise by {inr(rise)} to {inr(stress_emi)}"
                    + (f", {pct(stress_share)} of your savings." if stress_share else "."),
                )
            )

    plan = None
    if left is not None and left > 0 and level in ("comfortable", "manageable"):
        # Half of what is left, rounded down to a thousand: enough to matter,
        # while keeping the other half for the reserve and ordinary life.
        extra = (left / 2 / 1000).to_integral_value(ROUND_FLOOR) * 1000
        if extra >= 1000:
            plan = prepayment_plan(priced.principal, rate, months, extra)
            if plan.months_saved > 0:
                points.append(
                    Point(
                        "good",
                        f"Paying {inr(extra)} a month on top of the EMI would close the loan in "
                        f"{plan.months_to_close} months instead of {months} and save about "
                        f"{inr(plan.interest_saved)} in interest, if part-payments are free "
                        "under your agreement.",
                    )
                )

    if priced.fees:
        points.append(
            Point(
                "info",
                f"Fees of {inr(priced.fees)} bring the true cost to {inr(priced.total_cost)} on "
                f"{inr(priced.principal)} borrowed, of which {inr(priced.total_interest)} is "
                "interest.",
            )
        )

    final = level or "unknown"
    return Affordability(
        principal=priced.principal,
        annual_rate=rate,
        months=months,
        fees=priced.fees,
        emi=emi,
        total_interest=priced.total_interest,
        total_cost=priced.total_cost,
        savings=savings,
        share_of_savings=None if share is None else share.quantize(Decimal("0.1")),
        left_after_emi=None if left is None else _money(left),
        foir=None if foir is None else foir.quantize(Decimal("0.1")),
        stress_rate=stress_rate,
        stress_emi=stress_emi,
        stress_share=None if stress_share is None else stress_share.quantize(Decimal("0.1")),
        reserve_months=reserve,
        reserve_basis=basis,
        level=final,
        verdict=VERDICT_TEXT[final],
        points=points,
        plan=plan,
    )
