# How FinX Works

**From 40 pages of fine print to one evidence-backed decision.**

A guide for the team: what FinX does, how it works inside, what it is built with,
and why it matters.

---

## 1. The problem in one paragraph

Millions of Indians sign loan agreements they cannot realistically read: 20–40 pages
of legal language hiding lock-in periods, prepayment charges, penal charges and
bundled insurance. Some of those terms are not even allowed under current RBI rules,
but a borrower has no way to know. Existing tools (EMI calculators, comparison sites,
generic chatbots) never read the borrower's actual document, and a generic AI chatbot
will confidently make things up. For a loan, a confident wrong answer is worse than
no answer.

## 2. What FinX does

A borrower uploads their own loan agreement (PDF or Word) and asks questions in plain
English, such as *"Is there a lock-in period, and what would prepaying cost me?"* FinX:

- **Reads the real document**, clause by clause.
- **Answers in plain language**, in 5–6 sentences.
- **Shows the source for every sentence**: the clause number and page in the
  borrower's agreement, and the RBI circular (with a verified link to rbi.org.in)
  where regulation applies.
- **Checks the agreement against RBI rules that actually apply to this loan**, taking
  into account the loan type, the kind of lender, and the date the loan was signed.
- **Refuses to guess.** If it has no source, it says so, gives a general explanation
  of the terms, and points the borrower to a human adviser.

---

## 3. The core idea: no source, no answer

Everything in FinX follows one rule: **a confident answer is structurally impossible
without a source behind it.** That rule is enforced by code, not by asking the AI
nicely. Every request moves through three lanes.

```
LANE 1 — INGEST        (once per document)
  Upload → Parse → Split into clauses → Fingerprint → Embed → Index

LANE 2 — RETRIEVE      (every question)
  Question → Find matching clauses + RBI rules → Keep only rules that apply
           → Evidence gate: "do we have enough to answer?"
                 ├─ yes → Lane 3
                 └─ no  → Honest fallback

LANE 3 — RESPOND
  Write the answer from the sources → Check every sentence → Stream to screen
```

---

## 4. How each part works

### Lane 1 — Reading the document

**Parsing.** FinX reads PDFs (PyMuPDF) and Word files (python-docx). Scanned PDFs go
through OCR (Tesseract). Word tables stay whole rows, so that *"Prepayment charge | 3% |
on refinance"* keeps its meaning. Nothing is silently dropped: if a page can't be
read, FinX says so.

**Clause segmentation.** The document is split into its real clauses (1.1, 4.2, 11.3
and so on), because a citation saying *"clause 11.2, page 4"* is far more useful than
*"somewhere in the PDF"*.

**Knowing what the document is.** FinX works out the loan type (home, personal…),
the lender type (bank, NBFC, housing finance company…), the borrower type and the
date the loan was signed. It is careful to tell facts about the loan apart from
*quotations of rules*. An agreement that quotes an RBI circular on "personal loans" is
still a home loan.

**Versions and amendments.** Loans get revised. Some revisions reprint the whole
contract; others (amendments) reprint only what changed and say "everything else
stays". FinX tells the two apart and assembles the correct current version: amended
clauses are replaced, deleted clauses are removed, and untouched clauses carry
forward. A clause is only treated as deleted if the amendment *says* it is.

**Fingerprinting.** Every clause gets a content fingerprint (a hash). When a revised
agreement is uploaded, unchanged clauses are recognised and reused instead of being
processed again. On the demo documents, a revision reuses **85%** of the existing
work, and "what changed between versions" costs no AI calls at all.

**Embedding and indexing.** Each clause is turned into a vector (a list of numbers
capturing its meaning) by a language model that runs **locally on the machine**.
That's what lets *"can I close my loan early?"* find a clause about "prepayment",
even though the words differ.

### The RBI corpus

FinX holds six real RBI documents covering Key Facts Statements, penal charges, the
extension of the penal-charges deadline, floating-rate resets, the 2025 prepayment
charge directions, and the NBFC Fair Practices Code. Each one is catalogued in a
**manifest** with:

- its exact RBI reference number and date, read from the document itself;
- **who it applies to**: which lenders, which loan types, which borrowers;
- **when it takes effect**, which is often later than the date printed on it;
- a link to the official RBI page, each one checked by hand.

### Lane 2 — Finding the right evidence

**Applicability filter (the key idea).** Before ranking anything, FinX throws out
every RBI rule that does not apply to *this* loan: the wrong lender type, the wrong
loan type, or not yet in force when the loan was signed. A rule that doesn't govern
the loan can never reach the answer. This is the difference between saying *"this
clause conflicts with RBI Direction X"* and vaguely saying *"this clause looks risky"*.

**Hybrid search.** Two searches run together: one by **meaning** (vectors) and one
by **exact terms** (BM25 keyword scoring, which catches specific words like
"lock-in" or "3%"). Their scores are combined, then re-ranked with simple rules:
prefer the borrower's own clauses for "what does my contract say?", prefer
regulation for "is this allowed?", and avoid showing near-duplicates.

**The evidence gate.** FinX measures how strongly the best source matches the
question. The gate sits at **0.72**; below it, FinX will not answer confidently.
On the current test set the score ranges overlap (answerable questions 0.684–0.819,
unanswerable 0.663–0.695, measured 2026-12-25), so a few answerable questions also
land below the gate. Tuning it is open work.

### Lane 3 — Writing and checking the answer

**Generation.** The AI model receives only the 4–8 relevant clauses plus a short
summary of the document, never the whole agreement. It is instructed to cite a
source number after every factual sentence, and never to invent or convert figures.

**Verification (the safety net).** Before the answer is final, FinX checks every
sentence:

- Does it cite a source?
- Does the cited source actually support it?
- Does **every number** in the sentence appear in that source?

Anything that fails is removed. For example, "the lock-in is 18 months" is caught
when the clause says twelve, and "roughly Rs 1.9 lakh" is caught when the clause says
Rs 1,90,000. The check is plain code, not a second AI, because a checker that can
hallucinate is no check at all.

**Streaming.** The sources appear on screen first, then the answer streams in word by
word, so the borrower sees where the answer comes from before reading it.

### The honest fallback

When the gate says there isn't enough evidence (for example *"Can I pay my EMI in
cryptocurrency?"*), FinX shows three things, every time:

1. **"No source found"**, clearly marked in red.
2. **A general explanation** of the terms, such as what an EMI is. This comes from a
   separate AI prompt that is given no document and no RBI rules, and its output is
   filtered to remove any claim about regulation or about the borrower's own loan.
3. **An offer of a human adviser** for anything specific.

**Coverage notices.** Sometimes the answer depends on rules FinX doesn't hold. A loan
signed before 1 January 2026 is governed by older prepayment circulars that the 2025
Directions later replaced. FinX explains what the agreement says and states clearly
that it cannot confirm what the rules of that time allowed, instead of wrongly
applying the newer rule.

### If the AI service goes down

FinX uses NVIDIA's Nemotron model for fluent answers. If the service is slow (no
reply within 20 seconds), rejects the key, or is down, FinX switches automatically to
a built-in "quoting" mode that answers directly from the clauses, and shows a notice
explaining why. The demo never freezes, and FinX runs fully without any API key.

---

## 5. Tech stack

| Layer | Technology | Why |
|---|---|---|
| **Backend API** | Python 3.11, FastAPI, Pydantic | Fast, typed, auto-documented API |
| **Streaming** | Server-Sent Events (SSE) | Answers appear word by word |
| **PDF parsing** | PyMuPDF | Fast, accurate text extraction |
| **Word parsing** | python-docx | Keeps tables and headings intact |
| **OCR** | Tesseract | Reads scanned pages |
| **Embeddings** | BAAI/bge-small-en-v1.5 via fastembed (ONNX) | Semantic search that runs locally, no API key |
| **Vector index** | SQLite + NumPy (default); pgvector/Postgres (optional, not yet tested) | Runs anywhere, with no database server |
| **Keyword search** | BM25 (own implementation) | Catches exact terms and figures |
| **LLM** | NVIDIA NIM — Nemotron | Fluent, cited answers |
| **LLM fallback** | Built-in extractive (quoting) provider | Works with no key and when NVIDIA is down |
| **Frontend** | Next.js 15, React 19, TypeScript | Upload, chat and a live sources panel |
| **Styling** | Plain CSS | No fragile build toolchain |
| **Quality** | pytest (184 tests), Ruff | Correctness is checked, not assumed |
| **Deployment** | Runs locally; docker-compose provided | Demo-safe, no hosted dependency |

### Architecture principles (why the code is shaped this way)

- **Swappable parts.** The document parser and the AI model are *interfaces*, not
  fixed choices. A better parser or a different AI model can be plugged in without
  touching the rest of the system. Automated tests fail the build if this rule is
  broken.
- **One setting per choice.** The AI model, the embedder and the database are each
  chosen by a single setting in `.env`.
- **The AI never does the maths.** Money figures are meant to come from plain,
  tested code; the AI only explains them.

---

## 6. Benefits

**For borrowers**
- Understand their own loan in minutes instead of hours, in plain language.
- See exactly where every claim comes from, and check it themselves.
- Learn when a clause may conflict with RBI rules that actually apply to their loan.
- Get an honest "I don't know" instead of a confident wrong answer.

**For trust and safety**
- Every sentence is traceable to a source, and anything that isn't is removed.
- Wrong figures are caught automatically.
- Rules that don't apply to the loan never reach the answer.
- Uncertainty is shown, not hidden.

**For operations and cost**
- Runs on a laptop, with no database server and no required API key.
- Sends the AI only the relevant clauses, never the whole document, so costs stay flat.
- Re-uploading a revised agreement reuses most of the earlier work.
- Keeps working when the AI service fails.

## 7. Impact

- **Financial literacy at scale:** turns legal fine print into something any
  borrower can understand before they sign or refinance.
- **Borrower protection:** surfaces charges such as lock-ins and prepayment penalties
  that recent RBI directions restrict, backed by the actual circular.
- **Better decisions:** clear, sourced information for choosing, refinancing or
  challenging a loan.
- **A trustworthy AI pattern:** a working example of AI in finance that shows its
  evidence and declines when it has none, which is what regulated domains need.

---

## 8. A demo walkthrough

1. Open the app and upload `home_loan_agreement_A.docx`. FinX reads 58 clauses.
2. Ask *"Is there a lock-in period, and what would prepaying cost me?"* Sources
   appear first (clauses 11.2 and 11.3, and the RBI 2025 prepayment Directions), then
   a 5–6 sentence answer with citations.
3. Upload the revised `home_loan_agreement_A_v2.docx` and ask again. The answer
   changes: the lock-in has been removed, and the old clause cannot appear.
4. Ask *"Can I pay my EMI in cryptocurrency?"* You get the red "No source found"
   card, a general explanation, and the adviser offer.
5. Upload `personal_loan_agreement_2025.pdf` and ask about prepayment charges. A
   notice explains that the rules governing this older loan aren't held.

All demo loan documents are **synthetic** (fictional lender and borrower). The RBI
documents are real public circulars.

---

## 9. What's next (not yet built)

To keep the pitch honest, these are planned but **not** in the current build:
the automatic Key Facts Statement vs agreement mismatch table, voice input, and
Hindi/Gujarati answers. (The EMI and true-cost calculator and side-by-side offer
comparison now exist, in the "EMI & true cost" and "Compare & advise" tabs.)

---

*FinX provides source-backed decision support. It is not regulated financial or
legal advice.*
