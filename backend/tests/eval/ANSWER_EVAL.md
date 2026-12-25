# Answer-quality evaluation: how to label

The retrieval goldset (`goldset.jsonl`, scored by `run_eval.py`) checks that the
right clauses come back. This evaluation checks what happens after retrieval:
whether answers are correct, whether they cite the right sources, and whether
the citation checker (`app/rag/verify.py`) keeps and strips the right sentences.

It needs human labels in two places. Nothing is scored until they exist.

## 1. The gold set: `answer_goldset.jsonl`

Each of the 30 questions names a sample document (`doc`, `version`). The
document keys are defined in `DOCUMENTS` in `run_answer_eval.py`. Fill in three
fields per question:

| Field | What to write |
| --- | --- |
| `answerable` | `true` if the document or the RBI corpus answers the question, `false` if it does not. |
| `reference_answer` | A short correct answer in plain words, stating the figures the documents state. Leave it empty if `answerable` is `false`. |
| `expected_citations` | The sources a correct answer must cite. Use `doc:11.2` for clause 11.2 of the borrower's document (or `doc:SCHEDULE II`, or `doc:p3` for a page), `rbi:<id>` for any part of a circular (ids from `corpus/rbi/manifest.json`), or `rbi:<id>:<clause>` for one paragraph of it. |

The `intent` field says what each question probes. It is a note, not a label.

## 2. A run file: `runs/<name>.json`

```bash
python backend/tests/eval/run_answer_eval.py generate --out backend/tests/eval/runs/<name>.json
```

Each record shows the gate outcome, the verified `answer`, and every sentence the
model wrote, each marked with `kept` (true or false) and the checker's `reason`.
Fill in:

| Field | What to write |
| --- | --- |
| `sentences[].label_supported` | `true` if the cited passages really support the sentence, `false` if not. Read the sentence and its cited passages; ignore what the checker decided. Sentences with reason `no factual claim` are framing and can stay `null`. |
| `label_correct` | `true` if the verified `answer` is correct and complete enough for the borrower, `false` otherwise. Optional. |

Then score:

```bash
python backend/tests/eval/run_answer_eval.py score --run backend/tests/eval/runs/<name>.json
```

Regenerating, for example after a code change or with a different provider,
loses no work: pass `--carry-labels runs/<old>.json` and labels move across to
sentences whose text has not changed.

## What the scorer reports

| Metric | Meaning |
| --- | --- |
| Answerable questions answered | Questions labelled answerable that passed the evidence gate. |
| Unanswerable questions refused | Questions labelled unanswerable that the gate refused. |
| Citation precision / recall (micro) | Citations kept in the verified answer, matched against `expected_citations`. |
| Checker wrongly stripped a supported sentence | Of the sentences labelled supported, the share the checker removed. |
| Checker kept an unsupported sentence | Of the sentences labelled unsupported, the share the checker let through. |
| Answer token F1 vs reference | Word-overlap F1 between the verified answer and `reference_answer`. A rough proxy only. |
| Reference figures stated | Share of the figures in `reference_answer` that the answer also states. |
| Answers judged correct | From `label_correct`. |

Every metric prints the `n` it was computed over. A label left `null` or empty
removes that case from the metrics it would feed; it is never scored as wrong.

The checker's error rates depend on which provider wrote the answers. The
default extractive provider only quotes passages, so it rarely gives the checker
anything to strip. Label a run made with `FINX_LLM_PROVIDER=nemotron` to measure
the checker against fluent paraphrase.
