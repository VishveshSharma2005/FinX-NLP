"use client";

/**
 * Upload a document, ask about it, read a cited answer.
 *
 * Three visually separate zones, because they carry different weight: the
 * plain-language answer, the sources it came from, and any notice about what
 * FinX could not establish. Citations sit beside the answer rather than under
 * it -- they are not a footnote, they are the reason the answer is allowed to
 * exist.
 */

import { useCallback, useRef, useState } from "react";
import AdviceReport, { TermList } from "@/components/AdviceReport";
import {
  askQuestion,
  uploadDocument,
  type Advice,
  type ChatMeta,
  type Citation,
  type CoverageGap,
  type Fallback,
  type Narrative,
  type PersonalContext,
  type UploadResult,
} from "@/lib/api";

const SUGGESTIONS = [
  "I want a 10L loan at 10% for 5 years and save 40k a month with 10 months of emergency reserve. Should I take this loan?",
  "Is there a lock-in period before I can prepay my loan, and what would it cost?",
  "What penal charges apply if I miss an EMI payment?",
  "How much am I paying for insurance and was it optional?",
  "If interest rates go up, can the lender extend my tenure without asking me?",
];

type Turn = {
  question: string;
  answer: string;
  citations: Citation[];
  meta: ChatMeta | null;
  stripped: string[];
  degraded: string | null;
  fallback: Fallback | null;
  coverage: CoverageGap[];
  advice: Advice | null;
  narrative: Narrative | null;
  streaming: boolean;
  error: string | null;
};

const rupees = (value: number) =>
  `₹${Math.round(value).toLocaleString("en-IN")}`;

export default function ChatPanel({
  personal,
  onOpenAdvisor,
}: {
  /** The borrower's figures from Compare & advise, for "should I take this loan?". */
  personal?: PersonalContext;
  onOpenAdvisor?: () => void;
} = {}) {
  const [document, setDocument] = useState<UploadResult | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const handleUpload = useCallback(async (file: File) => {
    setUploading(true);
    setUploadError(null);
    try {
      setDocument(await uploadDocument(file));
      setTurns([]);
    } catch (error) {
      setUploadError(error instanceof Error ? error.message : String(error));
    } finally {
      setUploading(false);
    }
  }, []);

  const ask = useCallback(
    async (text: string) => {
      if (!document || !text.trim() || busy) return;
      setBusy(true);
      setQuestion("");

      const index = turns.length;
      setTurns((previous) => [
        ...previous,
        {
          question: text,
          answer: "",
          citations: [],
          meta: null,
          stripped: [],
          degraded: null,
          fallback: null,
          coverage: [],
          advice: null,
          narrative: null,
          streaming: true,
          error: null,
        },
      ]);

      const update = (patch: Partial<Turn>) =>
        setTurns((previous) =>
          previous.map((turn, i) => (i === index ? { ...turn, ...patch } : turn)),
        );

      try {
        await askQuestion(text, document.document_id, document.version, {
          onMeta: (meta) => update({ meta }),
          onCitations: (citations) => update({ citations }),
          onDelta: (delta) =>
            setTurns((previous) =>
              previous.map((turn, i) =>
                i === index ? { ...turn, answer: turn.answer + delta } : turn,
              ),
            ),
          onFallback: (fallback) => update({ fallback, streaming: false }),
          onCoverage: (coverage) => update({ coverage }),
          // A personal decision: the report arrives first, its written
          // summary later, once the model has finished and been checked.
          onAdvice: (advice) => update({ advice }),
          onAdviceNarrative: (narrative) => update({ narrative }),
          // The hosted model failed: its partial draft is void, and the
          // fallback's answer streams into a cleared box under a notice.
          onDegraded: ({ message }) => update({ degraded: message, answer: "" }),
          // Verification can only remove sentences, so the checked answer
          // always replaces the draft rather than adding to it.
          onVerified: ({ text: verified, stripped }) =>
            update({ answer: verified, stripped }),
          onError: (message) => update({ error: message, streaming: false }),
          onDone: () => update({ streaming: false }),
        }, undefined, personal);
      } catch (error) {
        // A thrown request must not leave the button stuck on "Thinking".
        update({
          error: error instanceof Error ? error.message : String(error),
          streaming: false,
        });
      } finally {
        setBusy(false);
      }
    },
    [busy, document, turns.length, personal],
  );

  return (
    <>
      <section className="panel">
        <h2>Your document</h2>
        <div className="row">
          <input
            ref={fileInput}
            type="file"
            accept=".pdf,.docx"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) void handleUpload(file);
            }}
          />
          <button type="button" onClick={() => fileInput.current?.click()} disabled={uploading}>
            {uploading ? "Reading the document…" : "Upload agreement (.docx or .pdf)"}
          </button>
          {document && (
            <span className="docline">
              <span className="name">{document.title}</span>
              <span className="pill">version {document.version}</span>
              <span className="muted">{document.clause_count} clauses</span>
              {document.reuse_percent > 0 && (
                <span className="muted">{document.reuse_percent}% of embeddings reused</span>
              )}
            </span>
          )}
        </div>

        {!document && !uploadError && (
          <p className="muted" style={{ marginTop: 12 }}>
            Try <code>corpus/samples/home_loan_agreement_A.docx</code>. Everything you ask is
            answered only from the clauses in the document you upload.
          </p>
        )}

        {uploadError && <p className="error">{uploadError}</p>}

        {document && document.warnings.length > 0 && (
          <details className="warnings">
            <summary>{document.warnings.length} note(s) from reading this document</summary>
            <ul>
              {document.warnings.map((warning, i) => (
                <li key={i}>{warning}</li>
              ))}
            </ul>
          </details>
        )}
      </section>

      {document && (
        <section className="panel">
          <h2>Ask about it</h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void ask(question);
            }}
            className="row"
          >
            <input
              type="text"
              className="ask-input"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="Ask about a charge, a clause, or a term…"
              disabled={busy}
            />
            <button type="submit" disabled={busy || !question.trim()}>
              {busy ? "Thinking…" : "Ask"}
            </button>
          </form>

          {turns.length === 0 && (
            <div className="suggestions">
              {SUGGESTIONS.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  className="ghost"
                  onClick={() => void ask(suggestion)}
                >
                  {suggestion}
                </button>
              ))}
            </div>
          )}
        </section>
      )}

      {[...turns].reverse().map((turn, index) => (
        <article key={turns.length - index} className="panel">
          <p className="q">{turn.question}</p>

          {turn.meta?.mode === "advice" ? (
            <p className="meta">
              personalised guidance · computed from your figures · {turn.meta.provider}
            </p>
          ) : turn.meta && (
            <p className="meta">
              version {turn.meta.version} · {turn.meta.considered} passages considered · best
              match {turn.meta.confidence.toFixed(2)} of {turn.meta.threshold?.toFixed(2) ?? "—"}{" "}
              · {turn.meta.provider}
            </p>
          )}

          {turn.advice ? (
            <div className="answer-grid single">
              <div>
                <p className="zone-label">Personalised guidance</p>
                {turn.advice.understood.length > 0 && (
                  <p className="understood">
                    <span className="muted">FinX understood: </span>
                    {turn.advice.understood.map((item) => (
                      <span key={item} className="pill">
                        {item}
                      </span>
                    ))}
                  </p>
                )}
                {turn.advice.used_saved.length > 0 && (
                  <p className="muted">
                    Also used from Compare &amp; advise: {turn.advice.used_saved.join(", ")}.
                  </p>
                )}
                {turn.advice.report ? (
                  <AdviceReport
                    report={turn.advice.report}
                    narrative={turn.narrative}
                    narrating={turn.streaming && !turn.narrative}
                  />
                ) : (
                  <>
                    <p className="note">
                      To tell you whether this loan suits you, FinX needs{" "}
                      {turn.advice.missing.join(", ")}. Include them in your question, for example
                      "10L at 10% for 5 years, I save 40k a month", or enter them in{" "}
                      {onOpenAdvisor ? (
                        <button type="button" className="linklike" onClick={onOpenAdvisor}>
                          Compare &amp; advise
                        </button>
                      ) : (
                        "Compare & advise"
                      )}
                      .
                    </p>
                    {turn.advice.terms.length > 0 && (
                      <>
                        <p className="zone-label">What this agreement charges</p>
                        <TermList terms={turn.advice.terms} />
                      </>
                    )}
                    <p className="footnote">{turn.advice.disclaimer}</p>
                  </>
                )}
              </div>
            </div>
          ) : turn.fallback ? (
            <div className="fallback">
              <p className="fallback-notice">{turn.fallback.notice}</p>
              <p className="fallback-reason">{turn.fallback.reason}</p>
              <h4>In general terms</h4>
              <p>{turn.fallback.explanation}</p>
              <h4>For your specific loan</h4>
              <p>{turn.fallback.advisor}</p>
            </div>
          ) : turn.error ? (
            <p className="error">{turn.error}</p>
          ) : (
            <div className="answer-grid">
              <div>
                <p className="zone-label">Answer</p>
                {turn.degraded && <p className="note">{turn.degraded}</p>}
                {turn.coverage.map((gap) => (
                  <p key={gap.superseded_by} className="coverage">
                    {gap.message}
                  </p>
                ))}
                <div className="answer">{turn.answer || (turn.streaming ? "…" : "")}</div>
                {turn.stripped.length > 0 && (
                  <p className="note" style={{ marginTop: 14 }}>
                    {turn.stripped.length} sentence(s) were removed because no retrieved clause
                    supported them.
                  </p>
                )}
              </div>

              <aside>
                <p className="zone-label">Sources</p>
                {turn.citations.map((citation) => (
                  <div
                    key={citation.chunk_id}
                    className={`cite ${citation.source === "rbi_corpus" ? "rbi" : ""}`}
                  >
                    <b>
                      [{citation.n}]{" "}
                      {citation.source === "rbi_corpus"
                        ? (citation.circular_id ?? "RBI")
                        : `Clause ${citation.clause_number ?? citation.page}`}
                      {citation.source === "rbi_corpus" && (
                        <span className="badge review">RBI</span>
                      )}
                    </b>
                    <span className="where">
                      {citation.source === "rbi_corpus"
                        ? citation.title
                        : `${citation.title} · page ${citation.page}`}
                    </span>
                    <details>
                      <summary>Read the clause</summary>
                      <p>{citation.text}</p>
                    </details>
                    {citation.source_url && (
                      <a href={citation.source_url} target="_blank" rel="noreferrer">
                        Open the circular on rbi.org.in →
                      </a>
                    )}
                  </div>
                ))}
                {turn.citations.length === 0 && turn.streaming && (
                  <p className="muted">Finding sources…</p>
                )}
              </aside>
            </div>
          )}
        </article>
      ))}
    </>
  );
}

export { rupees };
