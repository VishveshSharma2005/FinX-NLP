"""Recognise a personal "should I take this loan?" question, and read its figures.

Such a question is not answerable from a document: no clause says whether a
Rs 10 lakh loan suits someone who saves Rs 40,000 a month. Sent through
retrieval it scores below the evidence gate and gets the "no source" card,
which is honest and useless. Detected here, it goes to the advisor instead,
which prices the loan against the borrower's own figures and quotes what the
agreement charges.

Figures are read with regular expressions, never by a model, and each one is
reported back to the borrower as "what FinX understood" so a misreading is
visible rather than silently acted on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from app.risk.affordability import inr

_DECISION = re.compile(
    r"\b(should i|shall i|should we|can i afford|could i afford|afford|is it (?:a )?(?:good|wise|"
    r"right|safe|smart|ok|okay)|is this (?:a )?(?:good|wise|right|safe|smart)|worth (?:it|taking)|"
    r"go for|go ahead|take (?:this|the|a|that) loan|take it|recommend|suitable for me|"
    r"which (?:loan|bank|offer|option|one) (?:is )?(?:better|best|cheaper)|better option|"
    r"better deal|fit my (?:budget|finances)|within my budget|manageable|comfortable)\b",
    re.I,
)

# 10L, 10 lakh, 1.5 cr, 40k, Rs 40,000, ₹10,00,000, 40 thousand
_AMOUNT = re.compile(
    r"(?P<cur>₹|rs\.?|inr)?\s*(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
    r"(?P<unit>lakhs?|lacs?|lac|l\b|k\b|thousand|crores?|cr\b)?",
    re.I,
)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent|per cent|pc\b|p\.a)", re.I)
_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(years?|yrs?|yr|y\b|months?|mos?|mo\b)", re.I)

_UNITS = {
    "l": 100_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "lacs": 100_000,
    "k": 1_000,
    "thousand": 1_000,
    "cr": 10_000_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
}

# Which figure a nearby word says an amount is. Order matters only for ties.
_ROLES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "existing_emis",
        re.compile(
            r"existing emis?|current emis?|other emis?|already pay\w*|"
            r"running emis?",
            re.I,
        ),
    ),
    ("emergency_fund", re.compile(r"emergency|reserve|buffer|contingency", re.I)),
    ("monthly_savings", re.compile(r"sav\w*|surplus|left over|leftover|spare|invest\w*", re.I)),
    ("monthly_income", re.compile(r"income|salary|earn\w*|take[- ]home|in[- ]hand|ctc", re.I)),
    ("monthly_expenses", re.compile(r"expens\w*|spend\w*|rent|household|living cost", re.I)),
    ("principal", re.compile(r"loan|borrow\w*|lend|finance|amount|need|want|take", re.I)),
)

_WINDOW = 48


@dataclass
class Scenario:
    """What the question says about the borrower's situation."""

    is_advice: bool = False
    principal: Decimal | None = None
    annual_rate: Decimal | None = None
    months: int | None = None
    monthly_savings: Decimal | None = None
    monthly_income: Decimal | None = None
    monthly_expenses: Decimal | None = None
    existing_emis: Decimal | None = None
    emergency_months: Decimal | None = None
    emergency_fund: Decimal | None = None
    understood: list[str] = field(default_factory=list)

    def figures(self) -> dict[str, object]:
        return {
            name: value
            for name, value in {
                "principal": self.principal,
                "annual_rate": self.annual_rate,
                "months": self.months,
                "monthly_savings": self.monthly_savings,
                "monthly_income": self.monthly_income,
                "monthly_expenses": self.monthly_expenses,
                "existing_emis": self.existing_emis,
                "emergency_months": self.emergency_months,
                "emergency_fund": self.emergency_fund,
            }.items()
            if value is not None
        }


def _role(text: str, start: int, end: int) -> str | None:
    """The role named by the keyword closest to this span, within a window."""
    best: tuple[int, str] | None = None
    for role, pattern in _ROLES:
        lo, hi = max(0, start - _WINDOW), min(len(text), end + _WINDOW)
        for match in pattern.finditer(text, lo, hi):
            distance = start - match.end() if match.end() <= start else match.start() - end
            distance = max(distance, 0)
            if best is None or distance < best[0]:
                best = (distance, role)
    return best[1] if best else None


def parse_scenario(question: str) -> Scenario:
    """Read a borrower's figures from free text. Anything unclear is left unset."""
    text = question
    scenario = Scenario(is_advice=bool(_DECISION.search(text)))
    taken: list[tuple[int, int]] = []

    def free(start: int, end: int) -> bool:
        return all(end <= a or start >= b for a, b in taken)

    for match in _PERCENT.finditer(text):
        if scenario.annual_rate is None:
            scenario.annual_rate = Decimal(match.group(1))
            scenario.understood.append(f"interest rate {match.group(1)}%")
        taken.append(match.span())

    for match in _DURATION.finditer(text):
        if not free(*match.span()):
            continue
        value = Decimal(match.group(1))
        is_years = match.group(2).lower().startswith("y")
        role = _role(text, *match.span())
        if role == "emergency_fund":
            months = value * 12 if is_years else value
            scenario.emergency_months = months
            scenario.understood.append(f"emergency reserve of {months.normalize():f} months")
        elif scenario.months is None:
            scenario.months = int(value * 12) if is_years else int(value)
            scenario.understood.append(f"tenure of {scenario.months} months")
        taken.append(match.span())

    for match in _AMOUNT.finditer(text):
        if not match.group("num") or not free(*match.span("num")):
            continue
        unit = (match.group("unit") or "").lower()
        raw = Decimal(match.group("num").replace(",", ""))
        if not unit and not match.group("cur") and raw < 1000:
            continue  # a bare small number: a count, not money
        amount = raw * _UNITS.get(unit, 1)
        role = _role(text, match.start("num"), match.end())
        taken.append(match.span())

        if role is None:
            role = "principal" if scenario.principal is None else None
        if role is None or getattr(scenario, role) is not None:
            continue
        setattr(scenario, role, amount)
        label = {
            "principal": "loan amount",
            "monthly_savings": "monthly savings",
            "monthly_income": "monthly income",
            "monthly_expenses": "monthly expenses",
            "existing_emis": "existing EMIs",
            "emergency_fund": "emergency fund",
        }[role]
        scenario.understood.append(f"{label} {inr(amount)}")

    # "I want a 10L loan at 10% for 5 years" is a personal scenario even
    # without "should I": nothing in any agreement answers it.
    if not scenario.is_advice and scenario.principal and scenario.annual_rate and scenario.months:
        scenario.is_advice = True

    return scenario
