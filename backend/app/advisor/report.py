"""Personalised guidance: one loan or several, priced against the borrower's figures.

Three things the chat cannot do on its own, put together here:

* **Affordability** from :mod:`app.risk.affordability` -- does the EMI fit what
  this borrower saves, earns and holds in reserve?
* **Key terms** from :mod:`app.advisor.terms` -- what each agreement charges for
  closing early, paying late, or switching, quoted with clause and page.
* **Comparison** -- which offer costs least over its life, which is cheapest to
  get out of, and what that means for someone with these savings.

Everything numeric is computed here, in Python. The output also carries a list
of numbered *facts*: the same findings written as plain sentences. Those facts
are the only material a language model is given when it writes the short
narrative (:mod:`app.advisor.narrate`), and the verifier checks the narrative
against them, so a model can phrase the guidance but cannot change a figure in
it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.advisor.terms import KeyTerm, by_key, estimate_processing_fee, extract_terms
from app.core.contracts import LoanType
from app.db.documents import StoredDocument
from app.risk.affordability import (
    SHARE_COMFORTABLE,
    Affordability,
    Point,
    Profile,
    assess,
    inr,
    outstanding_after,
)

DISCLAIMER = (
    "FinX computes these figures from the numbers you entered and quotes the agreements "
    "directly. It is decision support, not regulated financial advice; confirm the final "
    "rate, fees and charges in your sanction letter and Key Facts Statement before signing."
)

PREPAYMENT_DIRECTIONS = "RBI/2025-26/64"

LENDER_NAMES = {
    "kotak": "Kotak Mahindra Bank",
    "axis": "Axis Bank",
    "hdfc": "HDFC Bank",
    "punjab": "Punjab Gramin Bank",
    "sbi": "State Bank of India",
    "icici": "ICICI Bank",
}


def lender_from(*names: str | None) -> str | None:
    lowered = " ".join(n for n in names if n).lower()
    for key, name in LENDER_NAMES.items():
        if key in lowered:
            return name
    return None


@dataclass
class OptionInput:
    label: str | None = None
    document: StoredDocument | None = None
    annual_rate: Decimal = Decimal("0")
    fees: Decimal | None = None
    rate_type: str = "unknown"


@dataclass
class OptionResult:
    label: str
    document: StoredDocument | None
    rate_type: str
    fee_source: str
    affordability: Affordability
    terms: list[KeyTerm]
    exit_cost: dict | None
    flags: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        doc = self.document
        return {
            "label": self.label,
            "document": None
            if doc is None
            else {
                "document_id": doc.document_id,
                "version": doc.version,
                "title": doc.title,
                "filename": doc.filename,
                "loan_type": doc.metadata.loan_type.value if doc.metadata.loan_type else None,
                "lender_class": doc.metadata.lender_class.value
                if doc.metadata.lender_class
                else None,
            },
            "rate_type": self.rate_type,
            "fee_source": self.fee_source,
            "affordability": self.affordability.as_dict(),
            "terms": [term.as_dict() for term in self.terms],
            "exit_cost": self.exit_cost,
            "flags": self.flags,
        }


def _where(term: KeyTerm) -> str:
    excerpt = term.excerpts[0]
    return f"clause {excerpt.clause_number}" if excerpt.clause_number else f"page {excerpt.page}"


def _flag(tone: str, text: str, *, term: str | None = None, url: str | None = None) -> dict:
    return {"tone": tone, "text": text, "term": term, "source_url": url}


def max_principal_for_emi(target_emi: Decimal, annual_rate: Decimal, months: int) -> Decimal:
    """The largest loan whose EMI is ``target_emi`` at this rate and tenure."""
    if annual_rate == 0:
        return target_emi * months
    r = annual_rate / Decimal(1200)
    growth = (1 + r) ** months
    return target_emi * (growth - 1) / (r * growth)


def months_for_emi(principal: Decimal, annual_rate: Decimal, target_emi: Decimal) -> int | None:
    """The tenure at which this loan's EMI falls to ``target_emi``, if any does."""
    if target_emi <= 0:
        return None
    if annual_rate == 0:
        return math.ceil(principal / target_emi)
    r = float(annual_rate) / 1200
    ratio = float(principal) * r / float(target_emi)
    if ratio >= 1:
        return None  # the interest alone exceeds the target
    return math.ceil(-math.log(1 - ratio) / math.log(1 + r))


def _round_down(value: Decimal, step: int = 10_000) -> Decimal:
    return (value / step).to_integral_value(rounding="ROUND_FLOOR") * step


def _option(
    option: OptionInput,
    index: int,
    *,
    principal: Decimal,
    months: int,
    profile: Profile,
    today: date,
    manifest,
) -> OptionResult:
    doc = option.document
    terms = extract_terms(doc.clauses) if doc else []
    found = by_key(terms)
    lender = lender_from(doc.filename if doc else None, doc.title if doc else None, option.label)
    label = option.label or lender or (doc.title if doc else None) or f"Option {index + 1}"

    fees = option.fees
    fee_source = "as you entered"
    if fees is None:
        estimate = estimate_processing_fee(found.get("processing_fee"), principal)
        if estimate:
            fees, basis = estimate
            fee_source = f"estimated at most: {basis}"
        else:
            fees = Decimal("0")
            fee_source = "not known: none entered, and no percentage found in the agreement"

    result = assess(
        principal, option.annual_rate, months, profile, fees=fees, rate_type=option.rate_type
    )
    flags: list[dict] = []
    if fee_source.startswith("not known"):
        # Otherwise an agreement that is silent on fees looks cheapest.
        flags.append(
            _flag(
                "warn",
                "No processing fee was entered or found in this agreement, so its true cost "
                "counts fees as ₹0; ask the lender for the fee before comparing.",
            )
        )

    # --- What getting out of the loan early would cost -------------------------
    exit_cost = None
    foreclosure = found.get("foreclosure")
    if foreclosure and foreclosure.found:
        if foreclosure.percent is not None and foreclosure.percent > 0:
            after = min(24, max(1, months // 2))
            outstanding = outstanding_after(principal, option.annual_rate, months, after)
            charge = (outstanding * foreclosure.percent / 100).quantize(Decimal("1"))
            exit_cost = {
                "after_months": after,
                "outstanding": float(outstanding),
                "percent": float(foreclosure.percent),
                "charge": float(charge),
            }
            flags.append(
                _flag(
                    "warn",
                    f"Closing early is charged at {foreclosure.headline} ({_where(foreclosure)}): "
                    f"about {inr(charge)} if you close after {after} months, when about "
                    f"{inr(outstanding)} would still be owed.",
                    term="foreclosure",
                )
            )
        elif foreclosure.is_zero:
            flags.append(
                _flag(
                    "good",
                    f'The agreement reads "{foreclosure.headline}" for closing early '
                    f"({_where(foreclosure)}); check which loan type that row covers.",
                    term="foreclosure",
                )
            )
        else:
            flags.append(
                _flag(
                    "info",
                    f"The agreement mentions foreclosure charges ({_where(foreclosure)}) without a "
                    "figure FinX could read; read the quoted wording.",
                    term="foreclosure",
                )
            )
    elif doc:
        flags.append(
            _flag("info", "FinX found no foreclosure or prepayment charge in this agreement.")
        )

    lock_in = found.get("lock_in")
    if lock_in and lock_in.found and lock_in.headline and not lock_in.is_zero:
        flags.append(
            _flag(
                "warn",
                f"Lock-in period of {lock_in.headline} ({_where(lock_in)}): you cannot close or "
                "part-pay the loan before it ends.",
                term="lock_in",
            )
        )

    penal = found.get("penal")
    if penal and penal.found and penal.headline:
        tone = "warn" if penal.percent is not None and penal.percent >= 18 else "info"
        flags.append(
            _flag(
                tone,
                f"A late EMI attracts penal charges of {penal.headline} ({_where(penal)}).",
                term="penal",
            )
        )

    rate_change = found.get("rate_change")
    if rate_change and rate_change.found and rate_change.unilateral:
        flags.append(
            _flag(
                "warn",
                f"The lender may change the rate, EMI or tenure at its own discretion "
                f"({_where(rate_change)}).",
                term="rate_change",
            )
        )

    insurance = found.get("insurance")
    if insurance and insurance.found and insurance.headline:
        flags.append(
            _flag(
                "info",
                f"An insurance premium of {insurance.headline} is stated ({_where(insurance)}); "
                "ask whether it is optional and whether it is added to the loan.",
                term="insurance",
            )
        )

    # --- Regulation that governs a loan taken out today -----------------------
    if (
        manifest is not None
        and foreclosure
        and foreclosure.percent
        and option.rate_type == "floating"
        and (doc is None or doc.metadata.loan_type is not LoanType.BUSINESS)
    ):
        directions = next(
            (d for d in manifest.documents if d.rbi_reference == PREPAYMENT_DIRECTIONS), None
        )
        applicability = getattr(directions, "applicability", None)
        effective = getattr(applicability, "effective_from", None)
        if directions and effective and today >= effective:
            flags.append(
                _flag(
                    "bad",
                    f"{directions.rbi_reference}, {directions.title}, applies to loans sanctioned "
                    f'on or after {effective:%d %B %Y} and covers "no pre-payment charges on '
                    'floating rate loans to individuals for non-business purposes". Taken today '
                    "as a floating-rate loan for personal use, ask the lender to confirm in "
                    "writing that this charge will not apply to you.",
                    term="foreclosure",
                    url=directions.source_url,
                )
            )

    return OptionResult(
        label=label,
        document=doc,
        rate_type=option.rate_type,
        fee_source=fee_source,
        affordability=result,
        terms=terms,
        exit_cost=exit_cost,
        flags=flags,
    )


def _guidance(best: OptionResult, principal: Decimal, months: int, profile: Profile) -> list[dict]:
    """Next steps written for this borrower, from their figures."""
    a = best.affordability
    steps: list[dict] = []
    savings = profile.savings

    if a.level in ("stretched", "unaffordable") and savings and savings > 0:
        target = (savings * SHARE_COMFORTABLE / 100).quantize(Decimal("1"))
        smaller = _round_down(max_principal_for_emi(target, a.annual_rate, months))
        longer = months_for_emi(principal, a.annual_rate, target)
        text = (
            f"To keep the EMI near {inr(target)}, 40% of your monthly savings, borrow about "
            f"{inr(smaller)} instead of {inr(principal)} over the same {months} months"
        )
        if longer and longer <= 360:
            text += (
                f", or keep the amount and stretch the tenure to {longer} months, which costs "
                "more interest overall"
            )
        steps.append({"tone": "warn", "text": text + "."})
    elif a.level == "comfortable":
        steps.append(
            {
                "tone": "good",
                "text": f"At {inr(a.emi)} a month this loan sits well within your savings; "
                "the decision rests on the charges below more than on the EMI.",
            }
        )
    elif a.level == "manageable":
        steps.append(
            {
                "tone": "info",
                "text": f"The EMI of {inr(a.emi)} is workable, but set up the auto-debit from an "
                "account that always holds at least one EMI extra, so a delayed salary never "
                "becomes a bounced EMI.",
            }
        )

    if a.plan and a.plan.months_saved > 0:
        part = by_key(best.terms).get("part_payment")
        free = part is not None and part.found and part.is_zero
        steps.append(
            {
                "tone": "good" if free else "info",
                "text": f"Put {inr(a.plan.extra_per_month)} a month towards part-payments to "
                f"finish {a.plan.months_saved} months early and save about "
                f"{inr(a.plan.interest_saved)} in interest"
                + (
                    "; the agreement states no charge for part-payment."
                    if free
                    else "; first confirm part-payment charges in the quoted clause."
                ),
            }
        )

    if best.rate_type != "fixed":
        steps.append(
            {
                "tone": "info",
                "text": f"Plan for the rate rising: at {a.stress_rate.normalize():f}% the EMI "
                f"would be {inr(a.stress_emi)}. Keep that difference in your reserve.",
            }
        )

    if a.fees:
        steps.append(
            {
                "tone": "info",
                "text": f"Negotiate the processing fee: {inr(a.fees)} is included in the true cost "
                f"({best.fee_source}).",
            }
        )

    steps.append(
        {
            "tone": "info",
            "text": "Before signing, ask for the Key Facts Statement and check that its annual "
            "percentage rate, fees and prepayment charges match what you compared here.",
        }
    )
    return steps


def build_report(
    options: list[OptionInput],
    *,
    principal: Decimal | float,
    months: int,
    profile: Profile,
    today: date | None = None,
    manifest=None,
) -> dict:
    """Assess each option, compare them, and write guidance and facts."""
    principal = Decimal(str(principal))
    today = today or date.today()
    results = [
        _option(
            option,
            i,
            principal=principal,
            months=months,
            profile=profile,
            today=today,
            manifest=manifest,
        )
        for i, option in enumerate(options)
    ]

    def severity(result: OptionResult) -> int:
        return sum(1 for f in result.flags if f["tone"] == "bad") * 2 + sum(
            1 for f in result.flags if f["tone"] == "warn"
        )

    ranked = sorted(
        range(len(results)),
        key=lambda i: (results[i].affordability.total_cost, severity(results[i])),
    )
    viable = [i for i in ranked if results[i].affordability.level != "unaffordable"]
    best_index = viable[0] if viable else ranked[0]
    best = results[best_index]

    comparison: list[str] = []
    if len(results) > 1:
        cheapest, dearest = results[ranked[0]], results[ranked[-1]]
        gap = dearest.affordability.total_cost - cheapest.affordability.total_cost
        if gap > 0:
            comparison.append(
                f"{cheapest.label} has the lowest true cost at "
                f"{inr(cheapest.affordability.total_cost)}, {inr(gap)} less than "
                f"{dearest.label} at {inr(dearest.affordability.total_cost)}."
            )
        else:
            comparison.append(
                f"All options cost the same over their life at "
                f"{inr(cheapest.affordability.total_cost)}, so the charges decide between them."
            )
        exits = [r for r in results if r.exit_cost]
        free_exit = [
            r
            for r in results
            if (term := by_key(r.terms).get("foreclosure")) and term.found and term.is_zero
        ]
        if exits and free_exit:
            costly = max(exits, key=lambda r: r.exit_cost["charge"])
            comparison.append(
                f"If you may repay early or switch lenders, {free_exit[0].label} states no "
                f"foreclosure charge, while closing {costly.label} after "
                f"{costly.exit_cost['after_months']} months would cost about "
                f"{inr(Decimal(str(costly.exit_cost['charge'])))}."
            )
        if best_index != ranked[0]:
            comparison.append(
                f"{results[ranked[0]].label} is cheapest but does not fit your savings, so "
                f"{best.label} is the better fit for you."
            )
        risky = [r.label for r in results if severity(r) >= 3]
        if risky:
            comparison.append(
                "Read the flagged clauses closely for " + ", ".join(risky) + " before choosing."
            )

    guidance = _guidance(best, principal, months, profile)

    facts: list[str] = []
    a = best.affordability
    facts.append(f"Verdict for your loan of {inr(principal)} over {months} months: {a.verdict}")
    facts.extend(point.text for point in a.points)
    # A flag several options share is one fact naming them all: the model is
    # given less to read, and cannot attribute it to only one of them.
    shared: dict[str, list[str]] = {}
    for result in results:
        ra = result.affordability
        facts.append(
            f"{result.label}: at {ra.annual_rate.normalize():f}% the EMI is {inr(ra.emi)}, the "
            f"interest is {inr(ra.total_interest)}, "
            + (
                "the processing fee is unknown and not included, "
                if result.fee_source.startswith("not known")
                else f"fees are {inr(ra.fees)}, "
            )
            + f"and the true cost is {inr(ra.total_cost)}."
        )
        for flag in result.flags:
            if flag["tone"] == "bad":
                shared.setdefault(flag["text"], []).append(result.label)
            else:
                facts.append(f"{result.label}: {flag['text']}")
    for text, labels in shared.items():
        facts.append(f"For {', '.join(labels)}: {text}")
    facts.extend(comparison)
    if len(results) > 1:
        facts.append(f"The best fit for your finances among these options is {best.label}.")
    facts.extend(step["text"] for step in guidance)

    return {
        "principal": float(principal),
        "months": months,
        "profile": {
            "monthly_savings": None if profile.savings is None else float(profile.savings),
            "monthly_income": None
            if profile.monthly_income is None
            else float(profile.monthly_income),
            "emergency_months": None
            if profile.emergency_months is None
            else float(profile.emergency_months),
        },
        "options": [result.as_dict() for result in results],
        "ranking": [results[i].label for i in ranked],
        "best": best.label,
        "best_index": best_index,
        "verdict": {"level": a.level, "text": a.verdict},
        "comparison": comparison,
        "guidance": guidance,
        "facts": facts,
        "disclaimer": DISCLAIMER,
    }


def missing_inputs(principal, annual_rate, months, profile: Profile) -> list[str]:
    """What FinX must still be told before it can judge affordability."""
    missing = []
    if not principal:
        missing.append("the loan amount")
    if annual_rate is None:
        missing.append("the interest rate you were offered")
    if not months:
        missing.append("the tenure")
    if profile.savings is None and profile.monthly_income is None:
        missing.append("how much you save each month (or your income and expenses)")
    return missing


__all__ = [
    "DISCLAIMER",
    "OptionInput",
    "Point",
    "build_report",
    "lender_from",
    "max_principal_for_emi",
    "missing_inputs",
    "months_for_emi",
]
