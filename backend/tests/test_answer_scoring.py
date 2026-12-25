"""The answer-quality scorer, on hand-built toy inputs.

These pin the arithmetic and the rule that an unlabelled case never counts
towards a metric. They do not contain, and are not, gold-set labels.
"""

from __future__ import annotations

import json

import pytest

from tests.eval.answer_scoring import (
    citation_keys,
    figure_recall,
    format_table,
    score_citations,
    score_run,
    token_f1,
)
from tests.eval.run_answer_eval import GOLDSET, _carry_labels

DOC_11_2 = {"source": "user_document", "document_id": "d", "clause_number": "11.2", "page": 4}
DOC_11_3 = {"source": "user_document", "document_id": "d", "clause_number": "11.3", "page": 4}
RBI_PREPAY = {"source": "rbi_corpus", "document_id": "rbi-x", "clause_number": "3", "page": 2}


def test_citation_keys_cover_clause_page_and_circular() -> None:
    assert citation_keys(DOC_11_2) == {"doc:11.2", "doc:p4"}
    assert citation_keys(RBI_PREPAY) == {"rbi:rbi-x", "rbi:rbi-x:3"}


def test_citation_precision_and_recall_counts() -> None:
    counts = score_citations([DOC_11_2, DOC_11_3, DOC_11_2], ["doc:11.2", "rbi:rbi-x"])
    # Duplicates collapse: two distinct predictions, one of them expected.
    assert (counts.predicted, counts.predicted_correct) == (2, 1)
    assert (counts.expected, counts.expected_found) == (2, 1)


def test_token_f1_ignores_citation_markers() -> None:
    assert token_f1("Lock-in is 12 months [1]", "lock-in is 12 months") == pytest.approx(1.0)
    assert token_f1("", "anything") == 0.0


def test_figure_recall_is_none_without_reference_figures() -> None:
    assert figure_recall("whatever", "no figures here") is None
    assert figure_recall("charge of 3% [2]", "a 3% charge after 12 months") == pytest.approx(0.5)


def _gold(**overrides) -> dict:
    case = {
        "id": "q1",
        "question": "?",
        "answerable": None,
        "reference_answer": "",
        "expected_citations": [],
    }
    return case | overrides


def _record(**overrides) -> dict:
    record = {
        "id": "q1",
        "gate": "answer",
        "error": None,
        "answer": "",
        "citations": [],
        "sentences": [],
        "label_correct": None,
    }
    return record | overrides


def _metric(score, name):
    return next(m for m in score.metrics if m.name.startswith(name))


def test_unlabelled_cases_feed_no_metric() -> None:
    score = score_run([_gold()], [_record(answer="something", citations=[DOC_11_2])])
    assert all(metric.n == 0 and metric.value is None for metric in score.metrics)
    assert score.unlabelled == ["q1"]


def test_refusing_an_answerable_question_counts_against_it() -> None:
    score = score_run([_gold(answerable=True)], [_record(gate="insufficient_evidence")])
    metric = _metric(score, "Answerable questions answered")
    assert (metric.value, metric.n) == (0.0, 1)


def test_checker_error_rates_skip_framing_sentences() -> None:
    sentences = [
        {"text": "a", "kept": False, "reason": "no citation", "label_supported": True},
        {"text": "b", "kept": True, "reason": "", "label_supported": True},
        {"text": "c", "kept": True, "reason": "", "label_supported": False},
        {"text": "d", "kept": False, "reason": "no citation", "label_supported": False},
        {"text": "e", "kept": True, "reason": "no factual claim", "label_supported": False},
        {"text": "f", "kept": True, "reason": "", "label_supported": None},
    ]
    score = score_run([_gold(answerable=True)], [_record(sentences=sentences)])
    stripped = _metric(score, "Checker wrongly stripped")
    kept = _metric(score, "Checker kept an unsupported")
    assert (stripped.value, stripped.n) == (0.5, 2)
    assert (kept.value, kept.n) == (0.5, 2)


def test_table_shows_a_dash_for_empty_metrics() -> None:
    table = format_table(score_run([_gold()], [_record()]))
    assert "| Citation precision (micro) | - | 0 |" in table


def test_carried_labels_attach_only_to_identical_text() -> None:
    old = [
        _record(
            answer="same",
            label_correct=True,
            sentences=[{"text": "kept text", "label_supported": True}],
        )
    ]
    new = [
        _record(
            answer="same",
            sentences=[
                {"text": "kept text", "label_supported": None},
                {"text": "new text", "label_supported": None},
            ],
        )
    ]
    carried = _carry_labels(new, old)[0]
    assert carried["label_correct"] is True
    assert [s["label_supported"] for s in carried["sentences"]] == [True, None]


def test_the_gold_set_ships_unlabelled_and_well_formed() -> None:
    rows = [json.loads(line) for line in GOLDSET.read_text(encoding="utf-8").splitlines() if line]
    assert 25 <= len(rows) <= 30
    assert len({row["id"] for row in rows}) == len(rows)
    for row in rows:
        assert row["question"].strip()
        assert set(row) >= {"reference_answer", "expected_citations", "answerable"}
