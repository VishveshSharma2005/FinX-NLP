"""Answer-quality evaluation: generate answers, then score them against human labels.

Two steps, because the second needs labels only a person can supply.

    # 1. Run every gold-set question through the chat pipeline on a fresh index
    #    and write what happened, sentence by sentence.
    python backend/tests/eval/run_answer_eval.py generate --out backend/tests/eval/runs/run.json

    # 2. Fill in the labels (see ANSWER_EVAL.md), then score.
    python backend/tests/eval/run_answer_eval.py score --run backend/tests/eval/runs/run.json

``generate`` builds its own temporary index from ``corpus/rbi`` and
``corpus/samples``, so it never reads or writes ``data/``. It uses the LLM and
embedding providers from the environment (by default the extractive provider
and the local embedding model) and records which ones ran. Each question goes
through the same steps as ``POST /chat``: ``retrieve_for_answer``, the evidence
gate, generation, citation verification. If a hosted model fails, the answer
falls back to the extractive provider, as the chat endpoint does, and the
record says so.

``--carry-labels`` copies ``label_supported`` and ``label_correct`` from an
earlier labelled run onto identical sentences and answers, so regenerating
does not throw labelling work away.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import IndexBackend, get_settings  # noqa: E402
from app.core.contracts import ParseSource  # noqa: E402
from app.core.corpus import load_manifest  # noqa: E402
from app.core.deps import (  # noqa: E402
    get_embedding_provider,
    get_llm_provider,
    get_parser_for,
    get_vector_index,
)
from app.providers.llm import ExtractiveProvider  # noqa: E402
from app.rag.coverage import find_gaps  # noqa: E402
from app.rag.gate import evaluate  # noqa: E402
from app.rag.generate import generate  # noqa: E402
from app.rag.ingest import MEDIA_TYPES, ingest_corpus, ingest_document  # noqa: E402
from app.rag.retrieve import build_topic_index, retrieve_for_answer  # noqa: E402

try:  # run as a script or imported as tests.eval.run_answer_eval
    from answer_scoring import format_table, score_run
except ImportError:  # pragma: no cover
    from tests.eval.answer_scoring import format_table, score_run

GOLDSET = Path(__file__).with_name("answer_goldset.jsonl")

# The gold set names documents by these keys. Each maps to a logical document
# id and its files in version order, ingested as successive versions.
DOCUMENTS: dict[str, tuple[str, list[str]]] = {
    "home_loan": (
        "loan-KHFL-HL-2026-0041872",
        ["home_loan_agreement_A.docx", "home_loan_agreement_A_v2.docx"],
    ),
    "home_kfs": ("kfs-KHFL-HL-2026-0041872", ["home_loan_kfs_A.docx"]),
    "personal_loan": (
        "loan-MFS-PL-2026-088214",
        ["personal_loan_agreement_v1.pdf", "personal_loan_agreement_v2.pdf"],
    ),
    "personal_loan_2025": ("loan-MFS-PL-2025", ["personal_loan_agreement_2025.pdf"]),
    "personal_kfs": ("kfs-MFS-PL-2026-088214", ["personal_loan_kfs.pdf"]),
}


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _citation(citation) -> dict:
    return {
        "source": citation.source_kind.value,
        "document_id": citation.document_id,
        "version": citation.version,
        "clause_number": citation.clause_number,
        "page": citation.page,
    }


async def _ingest(settings, index, embedder) -> dict[tuple[str, int], dict]:
    """Index the RBI corpus and every sample version; return what chat would store."""
    manifest = load_manifest(settings.rbi_corpus_dir)
    await ingest_corpus(
        corpus_dir=settings.rbi_corpus_dir,
        parser_for=lambda source: get_parser_for(source, settings),
        embedder=embedder,
        index=index,
        manifest=manifest,
    )

    stored: dict[tuple[str, int], dict] = {}
    for key, (document_id, files) in DOCUMENTS.items():
        previous = None
        for version, filename in enumerate(files, start=1):
            path = settings.sample_corpus_dir / filename
            source = ParseSource(
                content=b"",
                filename=filename,
                media_type=MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"),
            )
            result = await ingest_document(
                path=path,
                parser=get_parser_for(source, settings),
                embedder=embedder,
                index=index,
                document_id=document_id,
                version=version,
                base=previous,
            )
            previous = result.resolved
            stored[(key, version)] = {
                "document_id": document_id,
                "metadata": result.parsed.metadata,
                "summary": result.summary,
            }
    return stored


async def generate_run(cases: list[dict], *, carry: list[dict] | None = None) -> list[dict]:
    """Answer every case the way ``POST /chat`` would, and record each sentence."""
    base = get_settings()
    with tempfile.TemporaryDirectory() as directory:
        settings = base.model_copy(
            update={
                "index": IndexBackend.LOCAL,
                "local_index_path": Path(directory) / "answer_eval.sqlite3",
            }
        )
        index = get_vector_index(settings)
        embedder = get_embedding_provider(settings)
        provider = get_llm_provider(settings)
        manifest = load_manifest(settings.rbi_corpus_dir)
        topics = build_topic_index(manifest)

        stored = await _ingest(settings, index, embedder)
        records = []
        for case in cases:
            document = stored[(case["doc"], case["version"])]
            records.append(
                await _answer(case, document, settings, index, embedder, provider, manifest, topics)
            )
        index.close()

    return _carry_labels(records, carry) if carry else records


async def _answer(case, document, settings, index, embedder, provider, manifest, topics) -> dict:
    metadata = document["metadata"]
    retrieval = await retrieve_for_answer(
        case["question"],
        index=index,
        embedder=embedder,
        document_id=document["document_id"],
        version=case["version"],
        metadata=metadata,
        as_of=metadata.agreement_date,
        topic_index=topics,
        top_n=settings.rerank_top_n,
    )
    decision = evaluate(retrieval, threshold=settings.evidence_min_confidence)
    record = {
        "id": case["id"],
        "doc": case["doc"],
        "version": case["version"],
        "question": case["question"],
        "provider": provider.name,
        "model": provider.model,
        "gate": decision.outcome.value,
        "confidence": round(retrieval.confidence, 4),
        "threshold": decision.threshold,
        "coverage_notice": bool(
            find_gaps(case["question"], loan_date=metadata.agreement_date, manifest=manifest)
        ),
        "degraded": None,
        "error": None,
        "retrieved": [_citation(p.chunk.citation) for p in retrieval.passages],
        "answer": "",
        "citations": [],
        "sentences": [],
        "label_correct": None,
    }
    if not decision.passed:
        return record

    try:
        generated = await generate(
            case["question"], retrieval.passages, provider=provider, summary=document["summary"]
        )
    except Exception as exc:
        record["degraded"] = f"{type(exc).__name__}: {exc}"
        try:
            generated = await generate(
                case["question"],
                retrieval.passages,
                provider=ExtractiveProvider(),
                summary=document["summary"],
            )
        except Exception as fallback_exc:  # pragma: no cover - extractive does not fail
            record["error"] = f"{type(fallback_exc).__name__}: {fallback_exc}"
            return record

    answer = generated.answer
    record["answer"] = answer.text
    record["citations"] = [_citation(c) for c in answer.citations]
    record["sentences"] = [
        {
            "text": sentence.text,
            "kept": sentence.kept,
            "reason": sentence.reason,
            "support": round(sentence.support, 4),
            "citations": [_citation(c) for c in sentence.citations],
            "label_supported": None,
        }
        for sentence in answer.sentences
    ]
    return record


def _carry_labels(records: list[dict], previous: list[dict]) -> list[dict]:
    """Reuse labels from an earlier run where the text is identical."""
    old = {record["id"]: record for record in previous}
    for record in records:
        before = old.get(record["id"])
        if not before:
            continue
        if before.get("answer") == record["answer"]:
            record["label_correct"] = before.get("label_correct")
        labels = {s["text"]: s.get("label_supported") for s in before.get("sentences", [])}
        for sentence in record["sentences"]:
            sentence["label_supported"] = labels.get(sentence["text"])
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    gen = commands.add_parser("generate", help="Answer every gold-set question; write a run file.")
    gen.add_argument("--out", type=Path, required=True)
    gen.add_argument("--goldset", type=Path, default=GOLDSET)
    gen.add_argument("--carry-labels", type=Path, help="Earlier labelled run to copy labels from.")
    gen.add_argument("--only", nargs="*", help="Run only these question ids.")

    score = commands.add_parser("score", help="Score a labelled run against the gold set.")
    score.add_argument("--run", type=Path, required=True)
    score.add_argument("--goldset", type=Path, default=GOLDSET)
    score.add_argument("--markdown", type=Path, help="Also write the table to this file.")

    args = parser.parse_args()
    gold = load_jsonl(args.goldset)

    if args.command == "generate":
        cases = [c for c in gold if not args.only or c["id"] in args.only]
        carry = None
        if args.carry_labels:
            carry = json.loads(args.carry_labels.read_text(encoding="utf-8"))
        records = asyncio.run(generate_run(cases, carry=carry))
        args.out.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(records, indent=2, ensure_ascii=False) + "\n"
        args.out.write_text(text, encoding="utf-8")
        answered = sum(r["gate"] == "answer" for r in records)
        print(
            f"wrote {len(records)} records to {args.out} ({answered} answered, "
            f"{len(records) - answered} refused by the evidence gate)"
        )
        print(f"provider: {records[0]['provider'] if records else '-'}")
        return 0

    run = json.loads(args.run.read_text(encoding="utf-8"))
    result = score_run(gold, run)
    table = format_table(result)
    print(table)
    if result.unlabelled:
        print(f"\n{len(result.unlabelled)} of {len(gold)} gold-set questions have no labels yet.")
    if args.markdown:
        args.markdown.write_text(table + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
