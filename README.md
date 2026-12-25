# FinX

FinX answers an Indian borrower's questions about their own loan agreement (PDF or
Word). Each sentence of an answer is cited to a clause in a specific version of that
document, or to the RBI circular that governs that loan, and FinX declines to answer
when retrieval does not find enough evidence.

It is a retrieval-augmented system with a FastAPI backend, a Next.js frontend, and
an offline default configuration: a local embedding model, a SQLite vector index,
and an extractive answer composer. It needs no API key and no external service.

## Why this is non-trivial

**Retrieval over long contractual documents.** A loan agreement runs to 20–40 pages
written in one register about one loan, so most clauses look alike to an embedding
model. FinX treats the clause as the unit of retrieval and citation.
Segmentation (`parsers/lite/segment.py`) tries decimal clause numbering first, then
capitalised headings, then paragraphs, then whole pages, and reports which level it
used. Repeated page headers are stripped. Word tables are kept as whole rows, so a fee
stays attached to its amount. Scanned pages go to OCR, or produce an explicit warning;
they are never silently empty. Ranking (`rag/retrieve.py`) blends min-max-normalised
dense similarity with BM25, which is computed over the filtered candidate set, then
applies deterministic rerank rules and drops near-duplicates.

**Answers traceable to a document version.** Every clause carries a SHA-256 hash of
its normalised text (`core/text.py`). Normalisation covers presentation only
(whitespace, quote and dash glyphs); case, digits and punctuation are kept, so a
changed rate always changes the hash. Embeddings are stored by content hash and
chunks by version, so a revised agreement re-embeds only the clauses that changed.
Retrieval is scoped to one version by a hard SQL predicate, so a v1 clause cannot
appear in a v2 answer. A delta amendment, which reprints only what it changes, is
resolved against the previous version (`rag/versioning.py`). A clause is removed only
when the amendment says so in words; a clause the amendment does not mention carries
forward.

**Deterministic rules kept apart from generated text.** Every rupee figure comes from
Python using `Decimal` (`risk/emi.py`, `risk/affordability.py`); no model is asked for
a number. The answer prompt numbers the retrieved passages, and a post-hoc verifier
(`rag/verify.py`) removes any sentence that:

- cites no passage;
- cites a passage that does not share enough of its terms; or
- states a figure that does not appear in the passage it cites.

The verifier makes no model call. The default answer provider (`ExtractiveProvider`)
quotes passages and needs no model at all. A hosted model (NVIDIA Nemotron) is
optional, and if it fails or stalls the stream falls back to the extractive provider.

**A regulatory corpus whose applicability changes over time.** The RBI circulars
are catalogued in `corpus/rbi/manifest.json`, with each circular's loan types,
borrower types, lender classes, effective dates and dated repeals. The manifest is
parsed and validated as typed data (`core/corpus.py`). Corpus chunks inherit this
applicability record, and retrieval filters on it before scoring, against the
borrower document's detected metadata and date. If a value is unknown, the candidate
set gets wider rather than narrower. When a question concerns rules that a later
circular repealed, but which still governed an older loan, FinX shows a notice that
it does not hold those circulars (`rag/coverage.py`). Without that notice, the answer
would quietly lack the regulation that actually applied.

## Architecture

All paths are under `backend/app/`. `core/contracts.py` defines the interfaces
(`DocumentParser`, `EmbeddingProvider`, `LLMProvider`, `VectorIndex`), and
`core/deps.py` is the one module that names the concrete classes behind them.
`test_smoke.py` enforces two rules: `app.rag` imports no vendor SDK or HTTP client,
and nothing outside `app/parsers/` and `core/deps.py` imports a concrete parser.

```
 INGEST  (POST /documents)
 ------------------------------------------------------------------------------
 upload bytes
   -> routers/documents.py   document id from the loan account number,
                             next version number, skip exact re-uploads
   -> parsers/registry.py    picks one:
        parsers/lite/        PDF: PyMuPDF, Tesseract OCR fallback,
                             segment.py, detect.py, amendment.py
        parsers/docx/        Word: styles as headings, tables as whole rows
   -> rag/ingest.py
        rag/versioning.py    standalone, or amendment resolved against the base
        rag/chunk.py         clause -> chunk, split with overlap if > 1800 chars
        index.existing_hashes() -> embed only unseen hashes (providers/embeddings.py)
        index.upsert()           rag/index.py  (SQLite + numpy, default)
                                 rag/pgvector_index.py (Postgres + pgvector)
   -> db/documents.py        DocumentStore: clauses, metadata, pinned summary

 RBI corpus: scripts/build_index.py -> rag/ingest.ingest_corpus()
             (chunks inherit applicability from corpus/rbi/manifest.json)


 QUERY  (POST /chat, server-sent events)
 ------------------------------------------------------------------------------
 question
   -> advisor/scenario.py    "should I take this loan?"  -> advisor branch (below)
   -> rag/retrieve.py  retrieve_for_answer()
        search 1: borrower document, pinned to one version
        search 2: RBI corpus, filtered on applicability and agreement date
        each:     dense cosine (inside the index) + BM25 -> 0.65 / 0.35 blend
                  + rerank rules -> drop near-duplicates
        merge:    4 slots reserved for the borrower's document, rest by score
   -> rag/gate.py        best raw cosine >= threshold AND >= 1 document passage?
        no  -> rag/fallback.py   notice + general term explanation (no context
                                 sent to the model; output passes a claim filter)
                                 + "speak to an adviser"           -> SSE fallback
        yes -> rag/coverage.py   repealed-but-governing rules not held? -> SSE coverage
            -> SSE citations
            -> rag/generate.py   rules + pinned summary + numbered passages
                                 -> providers/llm.py (Extractive | Nemotron)
                                 -> SSE delta (draft)
            -> rag/verify.py     strip uncited / miscited / wrong-figure
                                 sentences                          -> SSE verified


 ADVISOR  (POST /advisor/assess, /advisor/narrate, and the chat branch above)
 ------------------------------------------------------------------------------
 borrower figures + 1-4 loan options
   -> risk/affordability.py  EMI vs savings, FOIR, reserve, +2 pt rate stress
   -> advisor/terms.py       foreclosure, part-payment, lock-in, processing fee,
                             penal, bounce, rate change, insurance: each
                             quoted verbatim with clause and page
   -> advisor/report.py      comparison + numbered plain-sentence "facts"
   -> advisor/narrate.py     optional model narrative, checked by rag/verify.py
                             with each fact standing in for a passage
```

The other endpoints are `GET /documents`, `GET /documents/{id}/clauses`,
`POST /calculator/emi`, `GET /advisor/library`, `POST /advisor/library/ingest`,
`GET /health`, and `GET /readyz`. `/readyz` reports which LLM, embedding and index
backends this process actually resolved to. Interactive API docs are served at
`/docs`.

The frontend (`frontend/`) has three tabs: chat over an uploaded agreement, offer
comparison with affordability, and an EMI and true-cost calculator.

## How to run it

The commands below were checked on Windows 11 with Python 3.11.9 and Node 22.
Python 3.11 or later is required, because the code uses `enum.StrEnum`.

```bash
git clone https://github.com/VishveshSharma2005/FinX-NLP.git && cd FinX-NLP

# 1. Backend dependencies (pinned in backend/requirements.txt)
python -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt      # Windows: .venv\Scripts\python.exe

# 2. Optional: configuration. Every setting has a working default; see below.
cp .env.example .env

# 3. Build the index from the RBI corpus and the synthetic sample agreement.
#    On first run this downloads BAAI/bge-small-en-v1.5 (~130 MB, ONNX via
#    fastembed) into data/models/; it runs offline after that.
.venv/bin/python scripts/build_index.py --reset

# 4. API on :8000
.venv/bin/python -m uvicorn app.main:app --reload --port 8000 --app-dir backend

# 5. Frontend on :3000 (separate terminal)
cd frontend && npm install && npm run dev
```

Open http://localhost:3000 and upload `corpus/samples/home_loan_agreement_A.docx`.
Then upload `home_loan_agreement_A_v2.docx`, which is a delta amendment of it, to see
version resolution and embedding reuse. `build_index.py` fills the vector index; the
document list only fills when files are uploaded through the API or the UI.

**Sample documents.** Every loan document in `corpus/samples/` is synthetic and
fictional, and each says so in its own text. The lenders (Meridian Housing Finance
Limited, Meridian Finserv Private Limited), borrowers, properties and account numbers
are invented. No real customer document is included. `corpus/rbi/` holds public RBI
circulars, which are real.

**On Windows without GNU make**, `./make.ps1 <target>` wraps the same steps
(`setup`, `index`, `dev`, `web`, `test`, `lint`). The `Makefile` provides the same
targets for POSIX.

**Optional system dependency:** Tesseract OCR is needed only for scanned PDFs.
Without it, image-only pages produce a parse warning instead of text. Set
`FINX_TESSERACT_CMD` if Tesseract is not on `PATH`.

### Docker Compose (unverified)

`docker-compose.yml` defines Postgres with pgvector, the API and the frontend.
**It has not been run end to end, and as configured it fails on the first insert.**
The compose file sets `FINX_EMBEDDING_PROVIDER=fake` by default. The `fake`
hashing embedder always emits 512-dimension vectors, but the pgvector `vector`
column is created with `FINX_EMBEDDING_DIM`, which defaults to 384 and is not set
by the compose file. Postgres rejects the first embedding written. Use the local
setup above; the pgvector index on its own is covered by
`backend/tests/test_pgvector_index.py` when a database is reachable
(`docker compose up -d db`).

### Configuration

Settings are read from the environment or from `.env` at the repository root
(`backend/app/config.py`). Application settings use the `FINX_` prefix.

| Variable | Default | Effect |
| --- | --- | --- |
| `FINX_LLM_PROVIDER` | `extractive` | `extractive` (deterministic, no key) or `nemotron` (NVIDIA NIM). |
| `NVIDIA_API_KEY` | empty | Required for `nemotron`. If it is missing, FinX logs a warning and uses `extractive`. |
| `FINX_LLM_MODEL` | `nvidia/nemotron-3-super-120b-a12b` | Model name sent to the NIM endpoint. |
| `FINX_EMBEDDING_PROVIDER` | `local` | `local` (BGE-small via fastembed), `fake` (hashing, used by tests), `nvidia`. |
| `FINX_EMBEDDING_MODEL`, `FINX_EMBEDDING_DIM` | `BAAI/bge-small-en-v1.5`, `384` | Embedding model and its dimension. |
| `FINX_INDEX` | `local` | `local` (SQLite + numpy, exact search) or `pgvector`. |
| `FINX_DATABASE_URL` | `postgresql+psycopg://finx:finx@localhost:5432/finx` | Used when `FINX_INDEX=pgvector`. |
| `FINX_LOCAL_INDEX_PATH` | `data/finx_local.sqlite3` | Holds the local index and the document store. |
| `FINX_EVIDENCE_MIN_CONFIDENCE` | `0.72` | Evidence-gate threshold on raw cosine similarity. |
| `FINX_RERANK_TOP_N` | `8` | Passages placed in the prompt. |
| `FINX_LLM_FIRST_TOKEN_TIMEOUT` | `20` | Seconds to wait for a hosted model's first token before falling back. |
| `FINX_OCR_ENABLED`, `FINX_TESSERACT_CMD` | `true`, empty | OCR fallback for scanned pages. |
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8000` | Where the frontend sends API requests. |

`python scripts/check_llm.py` sends one grounded question to the configured model. It
reports the time to first token and which sentences the verifier kept or removed.

### Tests

```bash
.venv/bin/python -m pytest backend/tests -q
.venv/bin/python -m ruff check backend scripts
```

The suite covers the parser contract (run against every registered parser and every
sample file), segmentation, versioning and amendment resolution, version isolation in
retrieval, the applicability filter, the verifier, the evidence gate and fallback
filter, EMI arithmetic, the advisor, and the API stream order. Some tests skip
depending on the machine: OCR tests without Tesseract, pgvector tests without a
reachable Postgres (`docker compose up -d db`), and the semantic-embedding checks
until the model has been downloaded.

## Evaluation

`backend/tests/eval/run_eval.py` scores retrieval against
`backend/tests/eval/goldset.jsonl`. The goldset is 10 hand-written questions about
the synthetic home-loan agreement (v1 and its v2 amendment) and the RBI corpus. Each
case states which clauses must be retrieved, which circular must be found (and for
some cases, ranked first), which text must not appear (for example a v1 lock-in
leaking into a v2 answer), and whether the question should come back below the
evidence threshold. The script reports three separate measures:

- **Clause recall**: did the clauses that answer the question come back?
- **Governing circular found**: did the circular that governs this loan come back,
  and rank first where the case requires it?
- **Refusal on unanswerable questions**: did questions the corpus cannot answer
  score below the threshold?

`--compare` reruns the same cases with dense similarity alone.

```bash
.venv/bin/python scripts/build_index.py --reset
.venv/bin/python backend/tests/eval/run_eval.py --compare
```

Result on a freshly built index (2026-12-25, default local embedding model):

| Mode | Cases passed | Clause recall (answerable) | Governing circular found | Unanswerable below threshold |
| --- | --- | --- | --- | --- |
| Dense only | 9 / 10 | 96% | 8 / 8 | 2 / 2 |
| Hybrid (default) | 10 / 10 | 100% | 8 / 8 | 2 / 2 |

**The 10/10 does not mean the app answers all ten questions.** Three of the eight
answerable questions score below the evidence-gate threshold, so the app refuses
them; see the first item under [Known limitations](#known-limitations).

This goldset is a regression check for retrieval, not a benchmark. It contains one
synthetic agreement and 10 questions. It does not measure the quality of generated
answers, or the precision and recall of the citation verifier.

### Answer quality and the citation checker

`backend/tests/eval/run_answer_eval.py` evaluates what retrieval cannot: whether the
answers are right, whether they cite the right sources, and whether the citation
checker (`rag/verify.py`) removes the right sentences. The gold set
(`backend/tests/eval/answer_goldset.jsonl`) has 30 questions across all seven sample
documents. They cover both versions of each agreement, both Key Facts Statements,
regulatory "is this allowed?" questions, a loan dated before the 2025 prepayment
Directions, and out-of-scope probes.

`generate` runs every question through the same steps as `POST /chat`, on an index
it builds from scratch. It records each sentence the model wrote and whether the
checker kept it. `score` then reports:

- whether answerable questions were answered and unanswerable ones refused;
- citation precision and recall against the expected citations;
- how often the checker stripped a sentence a person judged supported;
- how often it kept one a person judged unsupported;
- answer agreement with a reference (token F1 and figures stated), plus an optional
  human correctness label.

```bash
.venv/bin/python backend/tests/eval/run_answer_eval.py generate --out backend/tests/eval/runs/run.json
.venv/bin/python backend/tests/eval/run_answer_eval.py score --run backend/tests/eval/runs/run.json
```

**Results: none yet.** The questions ship without reference answers, expected
citations or sentence labels. Numbers will land here once those labels are written
and the scorer has been run. The labelling guide is
[backend/tests/eval/ANSWER_EVAL.md](backend/tests/eval/ANSWER_EVAL.md).

## Known limitations

### No single threshold separates answerable from unanswerable questions

This is the most important limitation in the current build. The evidence gate
refuses to answer when the best retrieved passage's raw cosine similarity is below
0.72. On the run above:

- answerable questions scored **0.684–0.819**;
- unanswerable questions scored **0.663–0.695**.

The ranges overlap: the answerable `insurance-cost` (0.684) scores below the
unanswerable `no-answer-crypto` (0.695), so no threshold on this score gets all ten
right. At 0.72, three answerable questions are refused and get "No source found"
instead of a cited answer:

- `lockin-v2` (0.713);
- `collateral` (0.716);
- `insurance-cost` (0.684).

`lockin-v2` is the amended-agreement version of the lock-in question, the case
that shows version scoping working.

The evaluation still reports 10/10 because it checks the threshold in only one
direction. Its refusal check runs only on the two questions marked unanswerable,
and asks whether they scored below the threshold. Nothing asks whether an
answerable question scored above it. The three refused questions pass on
retrieval (their clauses all come back), and the harness never sees that the gate
would then discard them.

The threshold has deliberately not been retuned to hide this: lowering it far
enough to answer `insurance-cost` would also answer `no-answer-crypto`. The
per-question scores and possible next steps are in
[docs/EVIDENCE_GATE_LIMITATION.md](docs/EVIDENCE_GATE_LIMITATION.md).

### Other limitations

- **The verifier is lexical.** It checks term overlap and exact figures. It can pass
  a sentence that reuses a clause's words and numbers but misstates their
  relationship, and it can strip a correct paraphrase that shares too few terms.
- **The evaluation is small**, as described above. The answer-quality harness
  exists, but its labels have not been written, so answer quality and the citation
  checker's error rates are unmeasured.
- **The RBI corpus is six circulars, curated by hand.** `scripts/fetch_rbi_corpus.py`
  and `scripts/seed_demo.py` are unimplemented stubs. Adding a circular means adding
  the file and a manifest entry, then rebuilding the index. The 2025 prepayment
  Directions repeal eight earlier circulars that FinX does not hold; for loans those
  older circulars governed, FinX shows a coverage notice instead.
- **Parsing is heuristic.** Segmentation and metadata detection (loan type, lender
  class, agreement date) are rule-based. Page numbers for Word files are derived from
  explicit page breaks only. Scanned PDFs need Tesseract.
- **English only.**
- **Single-user prototype.** There is no authentication, the document store is
  SQLite, and CORS allows only localhost. The pgvector backend is tested only when a
  Postgres instance is reachable, and the Docker Compose stack is unverified and
  fails as configured (see [Docker Compose](#docker-compose-unverified)).
- **The advisor's thresholds are rules of thumb** (EMI share of savings, FOIR,
  emergency reserve), not regulation. The report says which rule it applied.

## Repository layout

```
backend/app/        application code (see Architecture)
backend/tests/      pytest suite; eval/ holds the goldset and harness
corpus/rbi/         public RBI circulars + manifest.json (applicability data)
corpus/samples/     synthetic, fictional loan documents (see "Sample documents")
scripts/            build_index, parse_document, check_llm, make_sample_documents
frontend/           Next.js 15 / React 19 UI
docs/               HOW_FINX_WORKS.md, a non-technical walkthrough;
                    FinX_FINAL.pptx, the original hackathon pitch deck
```

## Authors

- **Vishvesh Sharma**, GLS University, Ahmedabad.
  GitHub: [@VishveshSharma2005](https://github.com/VishveshSharma2005)

## License

MIT; see [LICENSE](LICENSE).

FinX gives source-backed decision support. It is not regulated financial or legal
advice.
