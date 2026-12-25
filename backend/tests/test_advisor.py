"""Personalised guidance: affordability, key terms, comparison, and the chat hand-off.

The advisor gives a borrower an opinion about their own money, so the tests
lean on the places it could mislead: a misread figure, a charge attributed to
the wrong term, an agreement that says nothing about fees looking cheapest,
and a model sentence carrying a number FinX never computed.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.advisor.narrate import narrate, normalise_citations
from app.advisor.report import (
    OptionInput,
    build_report,
    max_principal_for_emi,
    missing_inputs,
    months_for_emi,
)
from app.advisor.scenario import parse_scenario
from app.advisor.terms import by_key, estimate_processing_fee, extract_terms
from app.config import IndexBackend, Settings
from app.core.contracts import Clause, DocumentKind, DocumentMetadata, LoanType
from app.db.documents import StoredDocument
from app.main import create_app
from app.providers.llm import ExtractiveProvider
from app.risk.affordability import Profile, assess, inr, outstanding_after, prepayment_plan
from app.risk.emi import monthly_emi

THE_QUESTION = (
    "i want to take 10L loan at 10% interest rates for 5 years of tenure, i have 40k of net "
    "savings each month with 10 months of emergency reserve funds? should i go for this loan?"
)


def _clause(ordinal: int, text: str, number: str | None = None, page: int = 1) -> Clause:
    return Clause(
        clause_id=f"c{ordinal}",
        ordinal=ordinal,
        number=number,
        text=text,
        page_start=page,
        page_end=page,
        content_hash=f"h{ordinal}",
    )


def _document(clauses: list[Clause], filename: str = "agreement.pdf") -> StoredDocument:
    return StoredDocument(
        document_id=f"doc-{filename}",
        version=1,
        title="LOAN AGREEMENT",
        filename=filename,
        kind=DocumentKind.LOAN_AGREEMENT,
        summary="",
        metadata=DocumentMetadata(loan_type=LoanType.PERSONAL),
        clauses=tuple(clauses),
        warnings=(),
        uploaded_at="2026-09-16T00:00:00+00:00",
    )


STRICT = [
    _clause(
        0,
        "6.1 Any prepayment shall attract a foreclosure charge of 4% of the principal "
        "outstanding. The lock-in period is twelve (12) months.",
        "6.1",
        2,
    ),
    _clause(
        1,
        "Schedule of Charges: Processing fee: 2% plus applicable taxes. Penal charges: "
        "24% per annum on overdue amounts. Cheque dishonour charges: Rs. 750 per instance.",
        None,
        3,
    ),
    _clause(
        2,
        "3.4 The Bank may in its sole and absolute discretion vary the rate of interest "
        "and the tenure from time to time.",
        "3.4",
        1,
    ),
]
LENIENT = [
    _clause(
        0,
        "Schedule of Charges. Foreclosure charges (For Floating rate loans): Nil. No "
        "Lock-in period for foreclosing the loan. Part payment charges: Nil.",
        None,
        9,
    ),
    _clause(
        1,
        "Processing Fee Charges: Up to 1% of the loan amount plus GST. Penal Charges: "
        "Financial Default: 8% p.a. above applicable interest rate.",
        None,
        9,
    ),
]


# --- Affordability -----------------------------------------------------------


def test_indian_digit_grouping() -> None:
    assert inr(1000000) == "₹10,00,000"
    assert inr(21247) == "₹21,247"
    assert inr(999) == "₹999"
    assert inr(12345678) == "₹1,23,45,678"


def test_the_borrowers_own_example_is_manageable() -> None:
    result = assess(
        1_000_000, 10, 60, Profile(monthly_savings=Decimal(40000), emergency_months=Decimal(10))
    )
    assert result.emi == Decimal("21247")
    assert result.left_after_emi == Decimal("18753")
    assert result.level == "manageable"
    assert any("53%" in p.text and "₹18,753" in p.text for p in result.points)
    assert any(p.tone == "good" and "10 months" in p.text for p in result.points)


def test_an_emi_larger_than_savings_is_unaffordable() -> None:
    result = assess(5_000_000, 9, 120, Profile(monthly_savings=Decimal(30000)))
    assert result.level == "unaffordable"
    assert any(p.tone == "bad" and "shortfall" in p.text for p in result.points)


def test_a_thin_reserve_makes_the_verdict_worse() -> None:
    profile = dict(monthly_savings=Decimal(60000))
    healthy = assess(1_000_000, 10, 60, Profile(**profile, emergency_months=Decimal(8)))
    thin = assess(1_000_000, 10, 60, Profile(**profile, emergency_months=Decimal(1)))
    order = ("comfortable", "manageable", "stretched", "unaffordable")
    assert order.index(thin.level) == order.index(healthy.level) + 1


def test_income_based_foir_is_reported_and_can_override_savings() -> None:
    profile = Profile(
        monthly_income=Decimal(50000), monthly_expenses=Decimal(10000), existing_emis=Decimal(20000)
    )
    result = assess(1_000_000, 10, 60, profile)
    # Savings of 20,000 leave the EMI just over them; FOIR is (20,000 + 21,247) / 50,000.
    assert result.foir == Decimal("82.5")
    assert result.level == "unaffordable"


def test_a_fixed_rate_is_not_stress_tested_as_if_it_could_move() -> None:
    fixed = assess(1_000_000, 10, 60, Profile(monthly_savings=Decimal(40000)), rate_type="fixed")
    assert not any("rate rose" in p.text for p in fixed.points)


def test_prepayment_plan_finishes_early_and_saves_interest() -> None:
    plan = prepayment_plan(Decimal(1_000_000), Decimal(10), 60, Decimal(9000))
    assert plan.months_to_close < 60
    assert plan.interest_saved > 0


def test_outstanding_balance_falls_to_zero_at_the_end() -> None:
    assert outstanding_after(Decimal(1_000_000), Decimal(10), 60, 60) <= Decimal(5)
    halfway = outstanding_after(Decimal(1_000_000), Decimal(10), 60, 30)
    assert Decimal(400_000) < halfway < Decimal(600_000)


def test_smaller_loan_and_longer_tenure_hit_the_target_emi() -> None:
    target = Decimal(16000)
    principal = max_principal_for_emi(target, Decimal(10), 60)
    assert abs(monthly_emi(principal, Decimal(10), 60) - target) <= 1
    months = months_for_emi(Decimal(1_000_000), Decimal(10), target)
    assert monthly_emi(Decimal(1_000_000), Decimal(10), months) <= target
    assert months_for_emi(Decimal(1_000_000), Decimal(24), Decimal(15000)) is None


# --- Reading the question ----------------------------------------------------


def test_the_borrowers_question_is_read_figure_by_figure() -> None:
    scenario = parse_scenario(THE_QUESTION)
    assert scenario.is_advice
    assert scenario.principal == Decimal(1_000_000)
    assert scenario.annual_rate == Decimal(10)
    assert scenario.months == 60
    assert scenario.monthly_savings == Decimal(40000)
    assert scenario.emergency_months == Decimal(10)
    assert scenario.emergency_fund is None


def test_income_expenses_and_existing_emis_are_told_apart() -> None:
    scenario = parse_scenario(
        "My salary is Rs 1,20,000 a month, expenses 60k, existing EMI 15000. Can I afford a "
        "50 lakh home loan at 8.5% for 20 years?"
    )
    assert scenario.monthly_income == Decimal(120000)
    assert scenario.monthly_expenses == Decimal(60000)
    assert scenario.existing_emis == Decimal(15000)
    assert scenario.principal == Decimal(5_000_000)
    assert scenario.months == 240


@pytest.mark.parametrize(
    "question",
    [
        "what if i want to prepay the loan? is there any charges for that?",
        "What penal charges apply if I miss an EMI payment?",
        "what is the repayment benifits for this loan?",
        "Is there a lock-in period before I can prepay my loan, and what would it cost?",
    ],
)
def test_questions_about_the_text_stay_with_the_cited_chat(question) -> None:
    assert not parse_scenario(question).is_advice


def test_a_bare_decision_question_is_advice_with_nothing_understood() -> None:
    scenario = parse_scenario("should i take this loan or not?")
    assert scenario.is_advice
    assert scenario.figures() == {}
    assert len(missing_inputs(None, None, None, Profile())) == 4


# --- Key terms ---------------------------------------------------------------


def test_each_term_is_quoted_with_its_figure_and_place() -> None:
    terms = by_key(extract_terms(STRICT))
    assert terms["foreclosure"].percent == Decimal(4)
    assert terms["foreclosure"].excerpts[0].clause_number == "6.1"
    assert "twelve (12) months" in terms["lock_in"].headline
    assert terms["processing_fee"].percent == Decimal(2)
    assert terms["penal"].percent == Decimal(24)
    assert terms["bounce"].headline == "Rs. 750"
    assert terms["rate_change"].unilateral


def test_nil_charges_and_absent_terms_are_reported_honestly() -> None:
    terms = by_key(extract_terms(LENIENT))
    assert terms["foreclosure"].is_zero
    assert terms["part_payment"].is_zero
    assert terms["processing_fee"].percent == Decimal(1)
    assert terms["penal"].headline == "8% p.a."
    assert not terms["bounce"].found
    assert not terms["insurance"].found


def test_a_lock_in_headline_is_never_a_charge() -> None:
    terms = by_key(extract_terms(STRICT))
    assert "%" not in (terms["lock_in"].headline or "")


def test_processing_fee_estimate_is_the_most_the_clause_allows() -> None:
    term = by_key(extract_terms(LENIENT))["processing_fee"]
    fee, basis = estimate_processing_fee(term, Decimal(1_000_000))
    assert fee == Decimal(10000)
    assert "1%" in basis


# --- The report --------------------------------------------------------------


def _profile() -> Profile:
    return Profile(monthly_savings=Decimal(40000), emergency_months=Decimal(10))


def test_comparison_ranks_by_true_cost_and_explains_exit_costs() -> None:
    report = build_report(
        [
            OptionInput(
                document=_document(STRICT, "strict-kotak.pdf"),
                annual_rate=Decimal("9.5"),
                rate_type="fixed",
            ),
            OptionInput(
                document=_document(LENIENT, "lenient-axis.pdf"),
                annual_rate=Decimal("9.75"),
                rate_type="floating",
            ),
        ],
        principal=1_000_000,
        months=60,
        profile=_profile(),
    )
    labels = [o["label"] for o in report["options"]]
    assert labels == ["Kotak Mahindra Bank", "Axis Bank"]
    strict = report["options"][0]
    assert strict["exit_cost"]["percent"] == 4.0
    assert any(f["term"] == "lock_in" for f in strict["flags"])
    assert report["ranking"][0] == "Axis Bank"  # lower fee outweighs the rate difference
    assert any("states no foreclosure charge" in line for line in report["comparison"])
    assert report["facts"] and report["guidance"]


def test_an_agreement_silent_on_fees_is_flagged_rather_than_looking_cheapest() -> None:
    silent = [_clause(0, "5.1 The Borrower shall repay the loan in equated monthly instalments.")]
    report = build_report(
        [OptionInput(document=_document(silent), annual_rate=Decimal(9))],
        principal=1_000_000,
        months=60,
        profile=_profile(),
    )
    option = report["options"][0]
    assert option["fee_source"].startswith("not known")
    assert any("counts fees as ₹0" in f["text"] for f in option["flags"])


def test_a_stretched_borrower_is_shown_a_loan_size_that_fits() -> None:
    report = build_report(
        [OptionInput(annual_rate=Decimal(10))],
        principal=1_000_000,
        months=36,
        profile=Profile(monthly_savings=Decimal(40000)),
    )
    assert report["verdict"]["level"] == "stretched"
    assert any("borrow about" in step["text"] for step in report["guidance"])


# --- The narrative -----------------------------------------------------------


class _Scripted:
    name = "scripted"
    model = "scripted-1"
    supported_languages = frozenset({"en"})

    def __init__(self, text: str) -> None:
        self.text = text

    async def complete(self, messages, **_):  # pragma: no cover - narrate streams
        raise AssertionError

    async def stream(self, messages, **_):
        for word in self.text.split(" "):
            yield word + " "


def test_loose_citation_styles_are_normalised() -> None:
    assert normalise_citations("It fits [2, 3].") == "It fits [2][3]."
    assert normalise_citations("It fits [Fact 4].") == "It fits [4]."
    assert normalise_citations("**It fits** [1 and 5].") == "It fits [1][5]."


@pytest.mark.asyncio
async def test_the_narrative_keeps_faithful_sentences_and_drops_invented_figures() -> None:
    facts = [
        "The EMI of ₹21,247 takes 53% of the ₹40,000 you save each month, leaving ₹18,753 a "
        "month to spare.",
        "Your emergency reserve covers 10 months, above the six months usually recommended.",
    ]
    provider = _Scripted(
        "Your EMI of ₹21,247 takes 53% of the ₹40,000 you save, leaving ₹18,753 to spare [1]. "
        "Your emergency reserve of 10 months is above the six months usually recommended [2]. "
        "Your EMI would only be ₹19,000 if you negotiate hard with the bank [1]."
    )
    result = await narrate(facts, provider=provider)
    assert "₹21,247" in result.text
    assert "10 months" in result.text
    assert "₹19,000" not in result.text
    assert len(result.stripped) == 1


@pytest.mark.asyncio
async def test_without_a_model_there_is_no_narrative_and_no_error_raised() -> None:
    result = await narrate(["A fact."], provider=ExtractiveProvider())
    assert result.text == ""
    assert result.error


# --- Endpoints ---------------------------------------------------------------


@pytest.fixture
def client(tmp_path) -> tuple[TestClient, Settings]:
    settings = Settings(
        _env_file=None,
        env="test",
        index=IndexBackend.LOCAL,
        local_index_path=tmp_path / "api.sqlite3",
        embedding_provider="fake",
    )
    return TestClient(create_app(settings)), settings


def _upload(client: TestClient, settings: Settings) -> str:
    agreement = settings.sample_corpus_dir / "home_loan_agreement_A.docx"
    if not agreement.is_file():
        pytest.skip("sample agreement not present")
    response = client.post(
        "/documents",
        files={"file": (agreement.name, agreement.read_bytes(), "application/octet-stream")},
    )
    assert response.status_code == 200, response.text
    return response.json()["document_id"]


def _events(client: TestClient, body: dict) -> dict[str, dict]:
    with client.stream("POST", "/chat", json=body) as response:
        assert response.status_code == 200
        raw = "".join(response.iter_text())
    events: dict[str, dict] = {}
    for block in raw.split("\n\n"):
        if block.startswith("event: "):
            name, _, data = block[7:].partition("\ndata: ")
            events.setdefault(name, json.loads(data))
    return events


def test_the_chat_answers_a_personal_decision_with_a_report(client) -> None:
    api, settings = client
    document_id = _upload(api, settings)
    events = _events(api, {"question": THE_QUESTION, "document_id": document_id})

    assert events["meta"]["mode"] == "advice"
    assert "fallback" not in events, "a personal question must not get the no-source card"
    report = events["advice"]["report"]
    assert report["verdict"]["level"] == "manageable"
    assert report["options"][0]["affordability"]["emi"] == 21247.0
    assert "advice_narrative" in events
    assert "done" in events


def test_a_bare_decision_question_uses_the_dashboard_figures(client) -> None:
    api, settings = client
    document_id = _upload(api, settings)

    bare = _events(api, {"question": "should i take this loan or not?", "document_id": document_id})
    assert bare["advice"]["report"] is None
    assert bare["advice"]["missing"]
    assert bare["advice"]["terms"], "the agreement's charges are shown even without figures"

    filled = _events(
        api,
        {
            "question": "should i take this loan or not?",
            "document_id": document_id,
            "profile": {"monthly_savings": 40000, "emergency_months": 10},
            "loan": {"principal": 1000000, "annual_rate": 10, "months": 60},
        },
    )
    assert filled["advice"]["report"]["verdict"]["level"] == "manageable"
    assert "loan amount" in filled["advice"]["used_saved"]


def test_assess_endpoint_and_library(client) -> None:
    api, settings = client
    document_id = _upload(api, settings)

    library = api.get("/advisor/library").json()
    assert any(entry["document_id"] == document_id for entry in library)

    response = api.post(
        "/advisor/assess",
        json={
            "principal": 1000000,
            "months": 60,
            "profile": {"monthly_savings": 40000},
            "options": [
                {"document_id": document_id, "annual_rate": 9.5},
                {"label": "Offer without an agreement", "annual_rate": 11, "fees": 5000},
            ],
        },
    )
    assert response.status_code == 200, response.text
    report = response.json()
    assert len(report["options"]) == 2
    assert report["best"] in report["ranking"]


def test_the_sample_library_refuses_paths_outside_the_folder(client) -> None:
    api, _ = client
    response = api.post("/advisor/library/ingest", json={"filename": "../rbi/manifest.json"})
    assert response.status_code == 404
