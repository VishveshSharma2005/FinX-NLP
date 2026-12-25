"""The terms that decide what a loan really costs, quoted from the agreement.

Comparing offers on the headline rate alone is how a borrower ends up with the
dearer loan: the difference is in the schedule of charges -- what closing early
costs, whether there is a lock-in, what a late EMI or a bounced mandate costs,
and whether the lender may change the rate on its own.

Bank agreements write these in wildly different shapes (a table cell reading
"Nil.", a clause reading "@2% of the pre-paid outstanding amount", a schedule
row reading "Upto 3 years - 4%+taxes"), so no parser can turn them into
reliable numbers. This module does not try. For each term it finds the passage
that states it and quotes that passage verbatim, with its clause and page, and
pulls out a short headline -- "2%", "Nil", "₹750" -- only when one sits right
after the term's name. The headline is a pointer into the quote, never a
replacement for it: the borrower is always shown the words.

Deterministic, no model and no index, so it runs on any stored document and
gives the same answer every time.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from app.core.contracts import Clause


@dataclass(frozen=True)
class TermSpec:
    key: str
    label: str
    pattern: re.Pattern[str]
    # What the borrower should know about this term, whichever lender wrote it.
    why: str


TERMS: tuple[TermSpec, ...] = (
    TermSpec(
        "foreclosure",
        "Closing the loan early (foreclosure)",
        re.compile(
            r"fore-?clos\w*|pre-?payment charges?|premature closure|pre-?closure|"
            r"pre-?payment/foreclosure|pre-?paid outstanding",
            re.I,
        ),
        (
            "What it costs to repay the whole loan early, including when you switch to a "
            "cheaper lender."
        ),
    ),
    TermSpec(
        "part_payment",
        "Part-payment",
        re.compile(r"part[- ]?(?:pre-?)?payment", re.I),
        "Whether you can pay extra towards the loan to finish sooner, and at what cost.",
    ),
    TermSpec(
        "lock_in",
        "Lock-in period",
        re.compile(r"lock[- ]?in", re.I),
        "A stretch at the start during which you cannot close or part-pay the loan.",
    ),
    TermSpec(
        "processing_fee",
        "Processing fee",
        re.compile(r"processing fees?|processing charges?", re.I),
        "A one-time fee, often deducted from the amount you receive.",
    ),
    TermSpec(
        "penal",
        "Late payment (penal charges)",
        re.compile(
            r"penal charges?|penal interest|default interest|overdue interest|"
            r"interest on overdue|additional interest",
            re.I,
        ),
        "What a late or missed EMI costs on top of the EMI itself.",
    ),
    TermSpec(
        "bounce",
        "EMI bounce / mandate return",
        re.compile(
            r"bounce\w*|dishono(?:u)?r\w*|instrument return|cheque return|"
            r"repayment instruction\s*/\s*instrument return",
            re.I,
        ),
        "A flat fee each time an EMI debit fails.",
    ),
    TermSpec(
        "rate_change",
        "Lender may change the rate",
        re.compile(
            r"(?:vary|modify|revis\w*|reset|recompute|chang\w*|increas\w*)[^.]{0,60}"
            r"(?:rate of interest|interest rate)|floating (?:rate|interest)",
            re.I,
        ),
        "Whether your EMI or tenure can move after you sign.",
    ),
    TermSpec(
        "insurance",
        "Insurance",
        re.compile(r"insurance", re.I),
        "Whether a policy is required or bundled, and whether its premium is added to the loan.",
    ),
)

_FIGURE = re.compile(
    r"\bnil\b|\bno (?:lock-?in(?: period)?|charges?|pre-?payment charges?|foreclosure charges?)\b|"
    r"\bnot applicable\b|\bNA\b|"
    r"\d+(?:\.\d+)?\s*%(?:\s*p\.?\s*a\.?)?|"
    r"(?:₹|rs\.?|inr)\s*\d[\d,]*(?:\.\d+)?(?:\s*/-)?",
    re.I,
)
_MONEY = re.compile(r"(?:₹|rs\.?|inr)\s*\d", re.I)
# A lock-in is a length of time, not a charge; its headline reads differently.
_DURATION = re.compile(
    r"\bno lock-?in(?: period)?\b|\bnil\b|(?:\b[a-z]+ )?\(?\d+\)?\s*(?:months?|years?)\b", re.I
)
# "Upto 25% of the principal outstanding repaid - NIL" states a threshold; the
# charge is what follows it.
_THRESHOLD = re.compile(
    r"(?:up\s?to|not exceed\w*|exceed\w*|more than|less than|above|below)\W*$", re.I
)
_PERCENT_LEFT = re.compile(r"\d\s*%")
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_ZERO = re.compile(r"\bnil\b|\bno (?:charges?|pre-?payment|foreclosure|lock)", re.I)
_UNILATERAL = re.compile(
    r"sole (?:and absolute )?discretion|absolute discretion|without (?:any )?(?:prior )?"
    r"(?:notice|intimation)|unilateral",
    re.I,
)
_SCHEDULE = re.compile(r"schedule of charges|charges applicable|type of charges|charges\*", re.I)

# Headlines must sit this close after the term's name to belong to it.
_HEADLINE_REACH = 160
_BEFORE, _AFTER = 70, 330


@dataclass(frozen=True)
class Excerpt:
    clause_number: str | None
    heading: str | None
    page: int
    quote: str
    headline: str | None


@dataclass
class KeyTerm:
    key: str
    label: str
    why: str
    found: bool
    headline: str | None = None
    excerpts: list[Excerpt] = field(default_factory=list)
    percent: Decimal | None = None
    is_zero: bool = False
    unilateral: bool = False

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "why": self.why,
            "found": self.found,
            "headline": self.headline,
            "percent": None if self.percent is None else float(self.percent),
            "is_zero": self.is_zero,
            "unilateral": self.unilateral,
            "excerpts": [
                {
                    "clause_number": e.clause_number,
                    "heading": e.heading,
                    "page": e.page,
                    "quote": e.quote,
                    "headline": e.headline,
                }
                for e in self.excerpts
            ],
        }


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _window(text: str, start: int, end: int) -> str:
    lo = max(0, start - _BEFORE)
    hi = min(len(text), end + _AFTER)
    # Start and finish on word boundaries so a quote never opens mid-word.
    if lo > 0:
        space = text.find(" ", lo)
        lo = space + 1 if 0 <= space < start else lo
    if hi < len(text):
        space = text.rfind(" ", end, hi)
        hi = space if space > end else hi
    quote = text[lo:hi].strip()
    return ("…" if lo > 0 else "") + quote + ("…" if hi < len(text) else "")


def _clause_label(clause: Clause) -> str | None:
    number = clause.number
    return number if number and number[0].isdigit() else None


def extract_terms(clauses: tuple[Clause, ...] | list[Clause]) -> list[KeyTerm]:
    """Find and quote each key term. A term not found is reported as not found."""
    results: list[KeyTerm] = []

    for spec in TERMS:
        candidates: list[tuple[float, int, Excerpt, str]] = []
        for clause in clauses:
            text = _flat(clause.text)
            is_schedule = bool(_SCHEDULE.search(text)) or text.lower().count("charges") >= 4
            for match in spec.pattern.finditer(text):
                after = text[match.end() : match.end() + _HEADLINE_REACH]
                figure = _headline(spec.key, after)
                headline = _tidy(figure.group(0)) if figure else None
                quote = _window(text, match.start(), match.end())

                score = 1.0
                if spec.key == "rate_change":
                    # What matters is who may change the rate, not a figure.
                    if _UNILATERAL.search(quote):
                        score += 2.5
                    if re.search(r"benchmark|reset|repo|external|spread", quote, re.I):
                        score += 1.0
                else:
                    if headline:
                        score += 3.0 - min(figure.start(), 120) / 60  # nearer is surer
                        if spec.key == "processing_fee" and "%" in headline:
                            score += 1.0  # the rate, not an upfront instalment of it
                    if is_schedule:
                        score += 2.0
                rest = quote.replace(match.group(0), "")
                if spec.key in ("part_payment", "foreclosure", "lock_in") and not re.search(
                    r"charge|fee|permit|allow|prepa|foreclos|lock", rest, re.I
                ):
                    score -= 1.5  # "earnest money / part payment" under a sale deed
                # A clause about cancelling a loan before disbursal is not
                # about closing it early, though both mention charges.
                if re.search(r"loan cancellation|cooling[- ]off", quote, re.I):
                    score -= 2.0
                candidates.append(
                    (
                        score,
                        clause.ordinal,
                        Excerpt(
                            clause_number=_clause_label(clause),
                            heading=clause.heading,
                            page=clause.page_start,
                            quote=quote,
                            headline=headline,
                        ),
                        quote,
                    )
                )

        if not candidates:
            results.append(KeyTerm(spec.key, spec.label, spec.why, found=False))
            continue

        candidates.sort(key=lambda c: (-c[0], c[1]))
        chosen: list[Excerpt] = []
        for _score, _ordinal, excerpt, quote in candidates:
            # Skip a window that mostly repeats one already chosen.
            if any(_overlap(quote, kept.quote) > 0.5 for kept in chosen):
                continue
            chosen.append(excerpt)
            if len(chosen) == 2:
                break

        best = chosen[0]
        term = KeyTerm(
            spec.key,
            spec.label,
            spec.why,
            found=True,
            headline=best.headline,
            excerpts=chosen,
        )
        if best.headline:
            if percent := _PERCENT.search(best.headline):
                term.percent = Decimal(percent.group(1))
            term.is_zero = bool(_ZERO.search(best.headline)) and term.percent is None
        if spec.key == "rate_change":
            term.unilateral = any(_UNILATERAL.search(e.quote) for e in chosen)
        results.append(term)

    return results


def _tidy(headline: str) -> str:
    """ "18% P. A." -> "18% p.a.": the spaced form reads as two sentence ends."""
    headline = re.sub(r"p\.\s*a\.?", "p.a.", headline.strip(), flags=re.I)
    return re.sub(r"\s*/-$", "", headline)


def _headline(key: str, after: str) -> re.Match[str] | None:
    """The first figure after a term's name that states that term."""
    if key == "rate_change":
        return None
    if key == "lock_in":
        return _DURATION.search(after)
    for figure in _FIGURE.finditer(after):
        phrase = figure.group(0).lower()
        if "lock" in phrase:
            continue  # "No lock-in" says nothing about what closing costs
        if key == "insurance" and not _MONEY.match(figure.group(0)):
            continue
        if key in ("part_payment", "foreclosure", "penal") and _THRESHOLD.search(
            after[: figure.start()]
        ):
            continue
        if key == "penal" and "%" not in phrase and _PERCENT_LEFT.search(after[: figure.start()]):
            continue  # "8% p.a. ... not exceeding INR 1,00,000": the rate is the charge
        return figure
    return None


def _overlap(a: str, b: str) -> float:
    left, right = set(a.lower().split()), set(b.lower().split())
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


def by_key(terms: list[KeyTerm]) -> dict[str, KeyTerm]:
    return {term.key: term for term in terms}


def estimate_processing_fee(term: KeyTerm | None, principal: Decimal) -> tuple[Decimal, str] | None:
    """A worst-case fee from a percentage the agreement states, and the words it came from.

    "Up to 1%" becomes 1% of the loan: the most the clause allows, which is the
    honest figure to compare on until the sanction letter says otherwise.
    """
    if term is None or not term.found or term.percent is None:
        return None
    fee = (principal * term.percent / 100).quantize(Decimal("1"))
    where = term.excerpts[0]
    place = f"clause {where.clause_number}" if where.clause_number else f"page {where.page}"
    return fee, f"{term.headline} of the loan amount, per {place}"
