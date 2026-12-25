"""Scoring for the answer-quality evaluation.

Pure functions over two inputs:

* the **gold set** (``answer_goldset.jsonl``): per question, a human-written
  ``reference_answer``, ``expected_citations`` and ``answerable`` label;
* a **run** (written by ``run_answer_eval.py generate``): what the system did
  with each question, every sentence the verifier saw, and a human
  ``label_supported`` per checked sentence plus an optional ``label_correct``
  per answer.

Nothing here calls a model, an index or the network, and nothing is scored
from a label that has not been filled in: an empty field excludes that case
from the metric it feeds, and every metric reports the ``n`` it was computed
over.

Citation keys, as written in ``expected_citations``:

* ``doc:11.2`` -- the borrower's document, clause 11.2 (any printed clause
  number, e.g. ``doc:SCHEDULE II``), or ``doc:p3`` for page 3;
* ``rbi:<document_id>`` -- any passage of that RBI circular, using the ids in
  ``corpus/rbi/manifest.json``;
* ``rbi:<document_id>:<clause>`` -- a specific paragraph of it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.rag.verify import figures

# --- Citations ---------------------------------------------------------------


def citation_keys(citation: dict) -> set[str]:
    """Every gold key a predicted citation satisfies."""
    clause = citation.get("clause_number")
    page = citation.get("page")
    if citation.get("source") == "rbi_corpus":
        document = citation.get("document_id")
        keys = {f"rbi:{document}"}
        if clause:
            keys.add(f"rbi:{document}:{clause}")
        return keys
    keys = set()
    if clause:
        keys.add(f"doc:{clause}")
    if page is not None:
        keys.add(f"doc:p{page}")
    return keys


def _unique(citations: Iterable[dict]) -> list[dict]:
    seen: list[tuple] = []
    unique: list[dict] = []
    for citation in citations:
        identity = (
            citation.get("source"),
            citation.get("document_id"),
            citation.get("clause_number"),
            citation.get("page"),
        )
        if identity not in seen:
            seen.append(identity)
            unique.append(citation)
    return unique


@dataclass(frozen=True)
class CitationCounts:
    """Counts behind micro-averaged citation precision and recall."""

    predicted: int
    predicted_correct: int
    expected: int
    expected_found: int


def score_citations(predicted: Iterable[dict], expected: Iterable[str]) -> CitationCounts:
    """Match the citations an answer kept against the gold keys.

    A predicted citation is correct if it satisfies any gold key; a gold key is
    found if any predicted citation satisfies it.
    """
    gold = {key.strip() for key in expected if key.strip()}
    cited = [citation_keys(c) for c in _unique(predicted)]
    return CitationCounts(
        predicted=len(cited),
        predicted_correct=sum(1 for keys in cited if keys & gold),
        expected=len(gold),
        expected_found=sum(1 for key in gold if any(key in keys for keys in cited)),
    )


# --- Answer text -------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*%?")
_STOP = frozenset(
    """a an the and or of to in on for by with is are be as at from this that it its
    your you their there any if will shall may can not no""".split()
)
_MARKER = re.compile(r"\[\d+\]")


def _tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall(_MARKER.sub(" ", text).lower()) if w not in _STOP]


def token_f1(prediction: str, reference: str) -> float:
    """Bag-of-words F1 between an answer and its reference, citation markers removed."""
    predicted, gold = _tokens(prediction), _tokens(reference)
    if not predicted or not gold:
        return 0.0
    remaining = list(gold)
    overlap = 0
    for token in predicted:
        if token in remaining:
            remaining.remove(token)
            overlap += 1
    if not overlap:
        return 0.0
    precision, recall = overlap / len(predicted), overlap / len(gold)
    return 2 * precision * recall / (precision + recall)


def figure_recall(prediction: str, reference: str) -> float | None:
    """Share of the reference's figures (rates, amounts, counts) that the answer states.

    ``None`` when the reference states no figure, so such cases do not dilute
    the mean.
    """
    wanted = figures(reference)
    if not wanted:
        return None
    return len(wanted & figures(_MARKER.sub(" ", prediction))) / len(wanted)


# --- One run against the gold set --------------------------------------------


@dataclass(frozen=True)
class Metric:
    name: str
    value: float | None
    n: int
    note: str = ""


@dataclass
class RunScore:
    metrics: list[Metric]
    per_question: list[dict] = field(default_factory=list)
    unlabelled: list[str] = field(default_factory=list)


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _is_labelled(case: dict) -> bool:
    return bool(
        case.get("reference_answer", "").strip()
        or case.get("expected_citations")
        or case.get("answerable") is not None
    )


def score_run(gold: list[dict], run: list[dict]) -> RunScore:
    """Score every metric the labels allow, and say over how many cases."""
    by_id = {record["id"]: record for record in run}

    answered_answerable = refused_answerable = 0
    refused_unanswerable = answered_unanswerable = 0
    citations = CitationCounts(0, 0, 0, 0)
    f1_scores: list[float] = []
    figure_scores: list[float] = []
    judged = judged_correct = 0

    supported = stripped_supported = 0
    unsupported = kept_unsupported = 0

    per_question: list[dict] = []
    unlabelled: list[str] = []

    for case in gold:
        record = by_id.get(case["id"])
        if record is None:
            continue
        if not _is_labelled(case):
            unlabelled.append(case["id"])

        answered = record.get("gate") == "answer" and not record.get("error")
        answerable = case.get("answerable")
        row = {"id": case["id"], "gate": record.get("gate"), "answered": answered}

        if answerable is True:
            answered_answerable += answered
            refused_answerable += not answered
        elif answerable is False:
            refused_unanswerable += not answered
            answered_unanswerable += answered

        expected = case.get("expected_citations") or []
        if answered and expected and answerable is not False:
            counts = score_citations(record.get("citations", []), expected)
            citations = CitationCounts(
                citations.predicted + counts.predicted,
                citations.predicted_correct + counts.predicted_correct,
                citations.expected + counts.expected,
                citations.expected_found + counts.expected_found,
            )
            row["citation_precision"] = _ratio(counts.predicted_correct, counts.predicted)
            row["citation_recall"] = _ratio(counts.expected_found, counts.expected)

        reference = case.get("reference_answer", "").strip()
        if answered and reference:
            row["token_f1"] = token_f1(record.get("answer", ""), reference)
            f1_scores.append(row["token_f1"])
            recall = figure_recall(record.get("answer", ""), reference)
            if recall is not None:
                row["figure_recall"] = recall
                figure_scores.append(recall)

        if record.get("label_correct") is not None:
            judged += 1
            judged_correct += bool(record["label_correct"])

        # The verifier's own decisions, against a human reading of each
        # sentence. Framing sentences it waves through ("no factual claim")
        # are not checks and are left out.
        for sentence in record.get("sentences", []):
            label = sentence.get("label_supported")
            if label is None or sentence.get("reason") == "no factual claim":
                continue
            if label:
                supported += 1
                stripped_supported += not sentence.get("kept")
            else:
                unsupported += 1
                kept_unsupported += bool(sentence.get("kept"))

        per_question.append(row)

    metrics = [
        Metric(
            "Answerable questions answered",
            _ratio(answered_answerable, answered_answerable + refused_answerable),
            answered_answerable + refused_answerable,
            "label: answerable = true",
        ),
        Metric(
            "Unanswerable questions refused",
            _ratio(refused_unanswerable, refused_unanswerable + answered_unanswerable),
            refused_unanswerable + answered_unanswerable,
            "label: answerable = false",
        ),
        Metric(
            "Citation precision (micro)",
            _ratio(citations.predicted_correct, citations.predicted),
            citations.predicted,
            "kept citations matching an expected citation",
        ),
        Metric(
            "Citation recall (micro)",
            _ratio(citations.expected_found, citations.expected),
            citations.expected,
            "expected citations the answer kept",
        ),
        Metric(
            "Checker wrongly stripped a supported sentence",
            _ratio(stripped_supported, supported),
            supported,
            "share of sentences labelled supported",
        ),
        Metric(
            "Checker kept an unsupported sentence",
            _ratio(kept_unsupported, unsupported),
            unsupported,
            "share of sentences labelled unsupported",
        ),
        Metric(
            "Answer token F1 vs reference (mean)",
            _mean(f1_scores),
            len(f1_scores),
            "answered questions with a reference",
        ),
        Metric(
            "Reference figures stated (mean)",
            _mean(figure_scores),
            len(figure_scores),
            "references that contain a figure",
        ),
        Metric(
            "Answers judged correct",
            _ratio(judged_correct, judged),
            judged,
            "label: label_correct",
        ),
    ]
    return RunScore(metrics=metrics, per_question=per_question, unlabelled=unlabelled)


def format_table(score: RunScore) -> str:
    """Markdown table of the metrics; a metric with n = 0 shows a dash."""
    lines = ["| Metric | Value | n | Computed over |", "| --- | --- | --- | --- |"]
    for metric in score.metrics:
        value = "-" if metric.value is None else f"{metric.value:.1%}"
        if metric.name.startswith("Answer token F1") and metric.value is not None:
            value = f"{metric.value:.3f}"
        lines.append(f"| {metric.name} | {value} | {metric.n} | {metric.note} |")
    return "\n".join(lines)
