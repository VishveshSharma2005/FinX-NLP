# Known limitation: the evidence-gate threshold does not separate the goldset

FinX refuses to answer when retrieval is weak. The evidence gate
(`backend/app/rag/gate.py`) compares one number, the best raw cosine similarity
among the retrieved passages, with a single threshold (`FINX_EVIDENCE_MIN_CONFIDENCE`,
default **0.72**). Below the threshold the chat endpoint returns the "No source
found" fallback instead of a cited answer.

That threshold was chosen on the assumption that answerable and unanswerable
questions score in separate bands. On the current build they do not.

## Measurement

The scores come from `backend/tests/eval/run_eval.py` on an index built from
scratch with `scripts/build_index.py --reset`, using the default local embedding
model (`BAAI/bge-small-en-v1.5`) and hybrid retrieval. The run date was
2026-12-25. Every case goes through `retrieve_for_answer`, the same function the
chat endpoint calls, so these are the scores the gate would see in the app.

| Case | Expected | Best cosine | vs 0.72 | Gate outcome in the app |
| --- | --- | --- | --- | --- |
| `penal-charges` | answerable | 0.819 | above | answers |
| `prepayment-near-duplicate` | answerable | 0.802 | above | answers |
| `lockin-v1` | answerable | 0.794 | above | answers |
| `penal-not-capitalised` | answerable | 0.773 | above | answers |
| `rate-reset` | answerable | 0.740 | above | answers |
| `collateral` | answerable | 0.716 | **below** | **"No source found"** |
| `lockin-v2` | answerable | 0.713 | **below** | **"No source found"** |
| `no-answer-crypto` | unanswerable | 0.695 | below | refuses (correct) |
| `insurance-cost` | answerable | 0.684 | **below** | **"No source found"** |
| `no-answer-tax` | unanswerable | 0.663 | below | refuses (correct) |

- Answerable questions: **0.684–0.819** (8 cases).
- Unanswerable questions: **0.663–0.695** (2 cases).

The two ranges overlap. `insurance-cost` (answerable, 0.684) scores below
`no-answer-crypto` (unanswerable, 0.695), so no single threshold on this score
can answer all eight answerable questions and refuse both unanswerable ones. At
0.72, three of the eight answerable questions are refused.

`lockin-v2` is the version-scoping showcase: the same lock-in question asked of
the amended agreement, where the lock-in has been deleted. Retrieval finds the
right clauses (100% clause recall), but the gate then withholds the answer.

## Why the evaluation still reports 10/10

`run_eval.py` scores each case on clause recall, whether the governing circular
was found, rank, and forbidden text. The threshold enters only one check:
`refusal_ok`, which is computed only for cases marked `expect_insufficient`, and
asks whether they scored *below* the threshold. No check asks whether an
answerable case scored *above* it.

So the three answerable cases pass. Their clauses were retrieved, and nothing in
the harness notices that the gate would then discard them. The harness measures
retrieval and the gate separately, while the app chains them.

## What has not been done

The threshold has not been retuned. Lowering it to admit `insurance-cost` would
also admit `no-answer-crypto`, which only moves the failure. Ways forward include
a gate that uses more than one score (for example the margin between the top
passages, or lexical evidence alongside dense similarity), a larger goldset to
measure the overlap properly, and an eval check that fails when an answerable
case lands below the threshold. None of these are implemented.

To reproduce:

```bash
.venv/bin/python scripts/build_index.py --reset
.venv/bin/python backend/tests/eval/run_eval.py --compare
```
