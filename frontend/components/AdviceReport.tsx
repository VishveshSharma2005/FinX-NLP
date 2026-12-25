"use client";

/**
 * A personalised report: the verdict, the figures behind it, what each
 * agreement charges, and what to do next.
 *
 * Shared by the chat (a single agreement, asked about in words) and the
 * Compare & advise tab (several offers side by side), so the two can never
 * disagree about how a verdict or a charge is shown.
 *
 * Every figure comes from the server's arithmetic. Every charge is shown with
 * the clause it was quoted from, because a headline like "2%" read out of a
 * schedule of charges is a pointer into the words, not a substitute for them.
 */

import type {
  AdviceReport as Report,
  Flag,
  KeyTerm,
  Narrative,
  OptionReport,
  Tone,
} from "@/lib/api";

export const rupees = (value: number | null | undefined) =>
  value == null ? "—" : `₹${Math.round(value).toLocaleString("en-IN")}`;

const percent = (value: number | null | undefined) =>
  value == null ? "—" : `${Math.round(value)}%`;

const LEVEL_LABEL: Record<Report["verdict"]["level"], string> = {
  comfortable: "Fits comfortably",
  manageable: "Manageable, with care",
  stretched: "Stretches your finances",
  unaffordable: "Does not fit",
  unknown: "Needs your figures",
};

const TONE_MARK: Record<Tone, string> = { good: "✓", info: "•", warn: "!", bad: "✕" };

// Rows of the comparison table, in the order a borrower weighs them.
const TERM_ROWS: { key: string; label: string }[] = [
  { key: "foreclosure", label: "Closing early" },
  { key: "part_payment", label: "Part-payment" },
  { key: "lock_in", label: "Lock-in" },
  { key: "penal", label: "Late EMI" },
  { key: "bounce", label: "EMI bounce" },
  { key: "rate_change", label: "Rate changes" },
  { key: "insurance", label: "Insurance" },
];

function Points({ items }: { items: { tone: Tone; text: string }[] }) {
  return (
    <ul className="points">
      {items.map((item, i) => (
        <li key={i} data-tone={item.tone}>
          <span className="mark" aria-hidden>
            {TONE_MARK[item.tone]}
          </span>
          <span>{item.text}</span>
        </li>
      ))}
    </ul>
  );
}

function place(term: KeyTerm) {
  const excerpt = term.excerpts[0];
  if (!excerpt) return "";
  return excerpt.clause_number ? `clause ${excerpt.clause_number}` : `page ${excerpt.page}`;
}

export function TermCell({ term }: { term: KeyTerm | undefined }) {
  if (!term || !term.found) return <span className="muted">Not found in the agreement</span>;
  const summary =
    term.key === "rate_change"
      ? term.unilateral
        ? "At the lender's discretion"
        : "Read the wording"
      : (term.headline ?? "Read the wording");
  const tone =
    term.key === "rate_change"
      ? term.unilateral
        ? "warn"
        : "info"
      : term.is_zero
        ? "good"
        : term.percent != null && term.percent > 0
          ? "warn"
          : "info";
  return (
    <div className="term-cell" data-tone={tone}>
      <span className="headline">{summary}</span>
      <details>
        <summary>{place(term)} · read the clause</summary>
        {term.excerpts.map((excerpt, i) => (
          <blockquote key={i}>
            {excerpt.quote}
            <cite>
              {excerpt.clause_number ? `Clause ${excerpt.clause_number}, ` : ""}page{" "}
              {excerpt.page}
            </cite>
          </blockquote>
        ))}
      </details>
    </div>
  );
}

function FlagList({ flags }: { flags: Flag[] }) {
  if (!flags.length) return null;
  return (
    <ul className="points">
      {flags.map((flag, i) => (
        <li key={i} data-tone={flag.tone}>
          <span className="mark" aria-hidden>
            {TONE_MARK[flag.tone]}
          </span>
          <span>
            {flag.text}
            {flag.source_url && (
              <>
                {" "}
                <a href={flag.source_url} target="_blank" rel="noreferrer">
                  Read the RBI direction →
                </a>
              </>
            )}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** Render "[3]" markers as small references that show the fact on hover. */
function NarrativeText({ text, facts }: { text: string; facts: string[] }) {
  const parts = text.split(/(\[\d+\])/g);
  return (
    <p className="narrative-text">
      {parts.map((part, i) => {
        const match = part.match(/^\[(\d+)\]$/);
        if (!match) return <span key={i}>{part}</span>;
        const n = Number(match[1]);
        return (
          <sup key={i} className="fact-ref" title={facts[n - 1] ?? ""}>
            {n}
          </sup>
        );
      })}
    </p>
  );
}

function Tiles({ option }: { option: OptionReport }) {
  const a = option.affordability;
  return (
    <div className="kpis">
      <div className="kpi">
        <div className="label">Monthly EMI</div>
        <div className="figure">{rupees(a.emi)}</div>
        <div className="muted">
          {a.months} months at {a.annual_rate}%
        </div>
      </div>
      <div className="kpi">
        <div className="label">Share of your savings</div>
        <div className="figure">{percent(a.share_of_savings)}</div>
        <div className="muted">
          {a.savings != null ? `of ${rupees(a.savings)} a month` : "enter your savings"}
        </div>
      </div>
      <div className="kpi">
        <div className="label">Left each month</div>
        <div className="figure">{rupees(a.left_after_emi)}</div>
        <div className="muted">after paying the EMI</div>
      </div>
      <div className="kpi">
        <div className="label">True cost</div>
        <div className="figure">{rupees(a.total_cost)}</div>
        <div className="muted">
          {rupees(a.total_interest)} interest + {rupees(a.fees)} fees
        </div>
      </div>
      {option.rate_type !== "fixed" && (
        <div className="kpi">
          <div className="label">EMI if rate +2%</div>
          <div className="figure">{rupees(a.stress_emi)}</div>
          <div className="muted">
            {a.stress_share != null ? `${percent(a.stress_share)} of savings` : "stress test"}
          </div>
        </div>
      )}
    </div>
  );
}

function ComparisonTable({ report }: { report: Report }) {
  const options = report.options;
  const termsOf = (option: OptionReport) =>
    Object.fromEntries(option.terms.map((term) => [term.key, term]));
  const byOption = options.map(termsOf);
  const cheapest = Math.min(...options.map((o) => o.affordability.total_cost));
  const hasDocuments = options.some((o) => o.document);

  return (
    <div className="table-scroll">
      <table className="compare">
        <thead>
          <tr>
            <th />
            {options.map((option, i) => (
              <th key={i}>
                {option.label}
                {i === report.best_index && <span className="badge best">Best fit</span>}
                {option.document && (
                  <span className="where">{option.document.filename}</span>
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>Interest rate</td>
            {options.map((o, i) => (
              <td key={i}>
                {o.affordability.annual_rate}%{" "}
                <span className="muted">{o.rate_type !== "unknown" ? o.rate_type : ""}</span>
              </td>
            ))}
          </tr>
          <tr>
            <td>Monthly EMI</td>
            {options.map((o, i) => (
              <td key={i} className="num">
                {rupees(o.affordability.emi)}
              </td>
            ))}
          </tr>
          <tr>
            <td>Fits your savings</td>
            {options.map((o, i) => (
              <td key={i}>
                <span className="level-chip" data-level={o.affordability.level}>
                  {LEVEL_LABEL[o.affordability.level]}
                </span>
                {o.affordability.share_of_savings != null && (
                  <span className="muted"> {percent(o.affordability.share_of_savings)}</span>
                )}
              </td>
            ))}
          </tr>
          <tr>
            <td>Total interest</td>
            {options.map((o, i) => (
              <td key={i} className="num">
                {rupees(o.affordability.total_interest)}
              </td>
            ))}
          </tr>
          <tr>
            <td>Fees</td>
            {options.map((o, i) => (
              <td key={i} className="num" title={o.fee_source}>
                {rupees(o.affordability.fees)}
                <span className="where">{o.fee_source}</span>
              </td>
            ))}
          </tr>
          <tr className="total">
            <td>True cost</td>
            {options.map((o, i) => (
              <td
                key={i}
                className={`num ${o.affordability.total_cost === cheapest ? "lowest" : ""}`}
              >
                {rupees(o.affordability.total_cost)}
              </td>
            ))}
          </tr>
          <tr>
            <td>Cost to close after 2 years</td>
            {options.map((o, i) => (
              <td key={i} className="num">
                {o.exit_cost ? (
                  <>
                    {rupees(o.exit_cost.charge)}
                    <span className="where">
                      {o.exit_cost.percent}% of {rupees(o.exit_cost.outstanding)} owed
                    </span>
                  </>
                ) : (
                  <span className="muted">—</span>
                )}
              </td>
            ))}
          </tr>
          {hasDocuments &&
            TERM_ROWS.map((row) => (
              <tr key={row.key}>
                <td>{row.label}</td>
                {options.map((o, i) => (
                  <td key={i}>
                    {o.document ? (
                      <TermCell term={byOption[i][row.key]} />
                    ) : (
                      <span className="muted">No agreement chosen</span>
                    )}
                  </td>
                ))}
              </tr>
            ))}
        </tbody>
      </table>
    </div>
  );
}

export function TermList({ terms }: { terms: KeyTerm[] }) {
  return (
    <div className="term-list">
      {terms.map((term) => (
        <div key={term.key} className="term-row">
          <div>
            <b>{term.label}</b>
            <span className="muted">{term.why}</span>
          </div>
          <TermCell term={term} />
        </div>
      ))}
    </div>
  );
}

export default function AdviceReport({
  report,
  narrative,
  narrating,
}: {
  report: Report;
  narrative: Narrative | null;
  narrating: boolean;
}) {
  const best = report.options[report.best_index];
  const single = report.options.length === 1;
  const level = report.verdict.level;

  return (
    <div className="advice">
      <div className="verdict" data-level={level}>
        <div className="verdict-label">{LEVEL_LABEL[level]}</div>
        <div className="verdict-text">{report.verdict.text}</div>
        <div className="muted">
          {rupees(report.principal)} over {report.months} months
          {!single && <> · best fit for you: {report.best}</>}
        </div>
      </div>

      <div className="narrative">
        <p className="zone-label">In plain words</p>
        {narrative?.text ? (
          <>
            <NarrativeText text={narrative.text} facts={narrative.facts} />
            <p className="muted">
              Written by {narrative.provider} from FinX's calculations only. Hover a number to see
              the fact behind it
              {narrative.stripped.length > 0 &&
                `; ${narrative.stripped.length} sentence(s) were removed because no calculation supported them`}
              .
            </p>
          </>
        ) : narrating ? (
          <p className="muted">Writing a short summary of your situation…</p>
        ) : (
          <p className="muted">
            {narrative?.error
              ? `No written summary: ${narrative.error}. Everything below is computed directly.`
              : "Everything below is computed directly from your figures."}
          </p>
        )}
      </div>

      <p className="zone-label">{single ? "Your figures" : `Your figures with ${best.label}`}</p>
      <Tiles option={best} />
      <Points items={best.affordability.points} />

      {!single && (
        <>
          <p className="zone-label">Side by side</p>
          <ComparisonTable report={report} />
          {report.comparison.length > 0 && (
            <Points items={report.comparison.map((text) => ({ tone: "info" as Tone, text }))} />
          )}
        </>
      )}

      {report.options.some((o) => o.flags.length > 0) && (
        <>
          <p className="zone-label">What to watch in the agreement</p>
          {report.options.map((option, i) =>
            option.flags.length ? (
              <div key={i} className="flag-group">
                {!single && <h4>{option.label}</h4>}
                <FlagList flags={option.flags} />
              </div>
            ) : null,
          )}
        </>
      )}

      {single && best.terms.length > 0 && (
        <>
          <p className="zone-label">What this agreement charges</p>
          <TermList terms={best.terms} />
        </>
      )}

      <p className="zone-label">Your next steps</p>
      <Points items={report.guidance} />

      <p className="footnote">{report.disclaimer}</p>
    </div>
  );
}
