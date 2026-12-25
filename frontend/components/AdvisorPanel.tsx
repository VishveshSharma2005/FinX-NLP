"use client";

/**
 * Compare & advise: the borrower's own figures, two to four loan offers, and a
 * personalised verdict on each.
 *
 * The offers are real agreements -- the synthetic samples shipped with FinX,
 * or anything the borrower has uploaded -- because the costs that separate one
 * loan from another sit in the schedule of charges, not in the headline rate.
 * The rate itself is typed in: agreements are templates, and the rate a
 * borrower is offered lives in their sanction letter.
 *
 * The figures the borrower enters here are shared with the chat, so "should I
 * take this loan?" asked there is answered with the same numbers.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import AdviceReport from "@/components/AdviceReport";
import {
  assessOffers,
  ingestSample,
  listLibrary,
  narrateOffers,
  type AdviceReport as Report,
  type AssessBody,
  type LibraryEntry,
  type Narrative,
  type PersonalContext,
  type RateType,
} from "@/lib/api";

type Offer = {
  id: number;
  label: string;
  document_id: string | null;
  filename: string | null;
  annual_rate: string;
  fees: string;
  rate_type: RateType;
};

const MAX_OFFERS = 4;

const toNumber = (value: string) => {
  const cleaned = value.replace(/[₹,\s]/g, "");
  if (cleaned === "") return null;
  const number = Number(cleaned);
  return Number.isFinite(number) ? number : null;
};

const show = (value: number | null | undefined) => (value == null ? "" : String(value));

function Field({
  id,
  label,
  hint,
  value,
  onChange,
  placeholder,
  step,
}: {
  id: string;
  label: string;
  hint?: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  step?: string;
}) {
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="number"
        min={0}
        step={step ?? "any"}
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
      {hint && <p className="muted field-hint">{hint}</p>}
    </div>
  );
}

export default function AdvisorPanel({
  personal,
  onPersonalChange,
}: {
  personal: PersonalContext;
  onPersonalChange: (next: PersonalContext) => void;
}) {
  const { profile, loan } = personal;
  const [library, setLibrary] = useState<LibraryEntry[]>([]);
  const [libraryError, setLibraryError] = useState<string | null>(null);
  const [reading, setReading] = useState<string | null>(null);
  const [offers, setOffers] = useState<Offer[]>([]);
  const [report, setReport] = useState<Report | null>(null);
  const [narrative, setNarrative] = useState<Narrative | null>(null);
  const [narrating, setNarrating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const nextId = useRef(1);
  const pending = useRef<AbortController | null>(null);
  const results = useRef<HTMLDivElement>(null);

  const refreshLibrary = useCallback(async () => {
    try {
      setLibrary(await listLibrary());
      setLibraryError(null);
    } catch (caught) {
      setLibraryError(caught instanceof Error ? caught.message : String(caught));
    }
  }, []);

  useEffect(() => {
    void refreshLibrary();
  }, [refreshLibrary]);

  const setProfile = (patch: Partial<PersonalContext["profile"]>) =>
    onPersonalChange({ ...personal, profile: { ...profile, ...patch } });
  const setLoan = (patch: Partial<PersonalContext["loan"]>) =>
    onPersonalChange({ ...personal, loan: { ...loan, ...patch } });

  const derivedSavings =
    profile.monthly_income != null && profile.monthly_expenses != null
      ? profile.monthly_income - profile.monthly_expenses - (profile.existing_emis ?? 0)
      : null;

  const addOffer = useCallback(
    (entry: LibraryEntry | null, documentId: string | null) => {
      setOffers((current) => {
        if (current.length >= MAX_OFFERS) return current;
        if (documentId && current.some((o) => o.document_id === documentId)) return current;
        return [
          ...current,
          {
            id: nextId.current++,
            label: entry?.lender ?? entry?.title ?? `Offer ${current.length + 1}`,
            document_id: documentId,
            filename: entry?.filename ?? null,
            annual_rate: show(loan.annual_rate),
            fees: "",
            rate_type: loan.rate_type ?? "floating",
          },
        ];
      });
    },
    [loan.annual_rate, loan.rate_type],
  );

  const choose = useCallback(
    async (entry: LibraryEntry) => {
      if (entry.document_id) {
        addOffer(entry, entry.document_id);
        return;
      }
      setReading(entry.filename);
      setError(null);
      try {
        const ingested = await ingestSample(entry.filename);
        addOffer(entry, ingested.document_id);
        void refreshLibrary();
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : String(caught));
      } finally {
        setReading(null);
      }
    },
    [addOffer, refreshLibrary],
  );

  const updateOffer = (id: number, patch: Partial<Offer>) =>
    setOffers((current) => current.map((o) => (o.id === id ? { ...o, ...patch } : o)));

  const savings = profile.monthly_savings ?? derivedSavings;
  const ready =
    offers.length > 0 &&
    (loan.principal ?? 0) > 0 &&
    (loan.months ?? 0) > 0 &&
    offers.every((o) => toNumber(o.annual_rate) != null) &&
    (savings != null || profile.monthly_income != null);

  const run = useCallback(async () => {
    if (!ready) return;
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;

    const body: AssessBody = {
      principal: loan.principal ?? 0,
      months: loan.months ?? 0,
      profile: { ...profile, existing_emis: profile.existing_emis ?? 0 },
      options: offers.map((offer) => ({
        label: offer.label.trim() || null,
        document_id: offer.document_id,
        annual_rate: toNumber(offer.annual_rate) ?? 0,
        fees: toNumber(offer.fees),
        rate_type: offer.rate_type,
      })),
      question:
        offers.length > 1
          ? "Which of these loans suits me best, and should I take it?"
          : "Should I take this loan?",
    };

    setBusy(true);
    setError(null);
    setNarrative(null);
    try {
      const computed = await assessOffers(body, controller.signal);
      setReport(computed);
      setBusy(false);
      results.current?.scrollIntoView({ behavior: "smooth", block: "start" });

      // The report is on screen; the written summary follows when the model
      // has finished and its sentences have been checked.
      setNarrating(true);
      try {
        setNarrative(await narrateOffers(body, controller.signal));
      } catch (caught) {
        if (!controller.signal.aborted) {
          setNarrative({
            text: "",
            stripped: [],
            provider: "",
            error: caught instanceof Error ? caught.message : String(caught),
            facts: [],
          });
        }
      } finally {
        if (pending.current === controller) setNarrating(false);
      }
    } catch (caught) {
      if (!controller.signal.aborted) {
        setError(caught instanceof Error ? caught.message : String(caught));
        setBusy(false);
      }
    }
  }, [loan.months, loan.principal, offers, profile, ready]);

  const years = loan.months ? (loan.months / 12).toFixed(loan.months % 12 ? 1 : 0) : null;
  const realBanks = library.filter((e) => e.real_bank_document);
  const others = library.filter((e) => !e.real_bank_document);

  const libraryButton = (entry: LibraryEntry) => {
    const added = offers.some((o) => entry.document_id && o.document_id === entry.document_id);
    return (
      <button
        key={entry.filename}
        type="button"
        className="ghost library-item"
        disabled={added || reading !== null || offers.length >= MAX_OFFERS}
        onClick={() => void choose(entry)}
      >
        <b>{entry.lender ?? entry.title ?? entry.filename}</b>
        <span className="muted">
          {entry.filename}
          {entry.loan_type ? ` · ${entry.loan_type} loan` : ""}
          {!entry.document_id && (entry.slow ? " · scanned, about 2 min to read" : " · not read yet")}
        </span>
        <span className="action">
          {reading === entry.filename
            ? "Reading…"
            : added
              ? "Added"
              : entry.document_id
                ? "Add"
                : "Read & add"}
        </span>
      </button>
    );
  };

  return (
    <>
      <section className="panel">
        <h2>Your situation</h2>
        <p className="sub" style={{ marginBottom: 16 }}>
          FinX uses these figures to judge whether a loan fits you. They stay in this browser and
          are also used when you ask the chat "should I take this loan?".
        </p>
        <div className="form-grid">
          <Field
            id="adv-principal"
            label="Loan amount (₹)"
            value={show(loan.principal)}
            onChange={(v) => setLoan({ principal: toNumber(v) })}
          />
          <Field
            id="adv-months"
            label="Tenure (months)"
            hint={years ? `${years} years` : undefined}
            value={show(loan.months)}
            onChange={(v) => setLoan({ months: toNumber(v) })}
            step="1"
          />
          <Field
            id="adv-rate"
            label="Rate you were offered (%)"
            hint="Used for new offers; edit each offer below"
            value={show(loan.annual_rate)}
            onChange={(v) => setLoan({ annual_rate: toNumber(v) })}
            step="0.01"
          />
          <Field
            id="adv-savings"
            label="Monthly savings (₹)"
            hint={
              derivedSavings != null && profile.monthly_savings == null
                ? `Worked out from income: ₹${derivedSavings.toLocaleString("en-IN")}`
                : "What is left each month after all expenses and EMIs"
            }
            value={show(profile.monthly_savings)}
            onChange={(v) => setProfile({ monthly_savings: toNumber(v) })}
          />
          <Field
            id="adv-reserve"
            label="Emergency reserve (months)"
            hint="How many months of expenses your savings would cover"
            value={show(profile.emergency_months)}
            onChange={(v) => setProfile({ emergency_months: toNumber(v) })}
          />
        </div>

        <details className="more-figures">
          <summary>Add income and existing EMIs (optional, for the debt-to-income check)</summary>
          <div className="form-grid">
            <Field
              id="adv-income"
              label="Monthly take-home income (₹)"
              value={show(profile.monthly_income)}
              onChange={(v) => setProfile({ monthly_income: toNumber(v) })}
            />
            <Field
              id="adv-expenses"
              label="Monthly expenses (₹)"
              hint="Rent, bills, household; not EMIs"
              value={show(profile.monthly_expenses)}
              onChange={(v) => setProfile({ monthly_expenses: toNumber(v) })}
            />
            <Field
              id="adv-emis"
              label="Existing EMIs (₹ a month)"
              value={show(profile.existing_emis)}
              onChange={(v) => setProfile({ existing_emis: toNumber(v) ?? 0 })}
            />
            <Field
              id="adv-fund"
              label="Emergency fund (₹)"
              hint="If given, FinX works out the months itself"
              value={show(profile.emergency_fund)}
              onChange={(v) => setProfile({ emergency_fund: toNumber(v) })}
            />
          </div>
        </details>
      </section>

      <section className="panel">
        <h2>Offers to compare</h2>
        <p className="sub" style={{ marginBottom: 14 }}>
          Choose up to {MAX_OFFERS} agreements. FinX reads each one's schedule of charges and quotes
          it; enter the interest rate from each lender's sanction letter or Key Facts Statement.
        </p>

        {libraryError && <p className="error">Could not load the agreements: {libraryError}</p>}

        {realBanks.length > 0 && (
          <>
            <p className="zone-label">Bank agreements</p>
            <div className="library">
              {realBanks.map(libraryButton)}
            </div>
          </>
        )}
        {others.length > 0 && (
          <details className="more-figures" open={realBanks.length === 0}>
            <summary>Sample and uploaded agreements ({others.length})</summary>
            <div className="library">
              {others.map(libraryButton)}
            </div>
          </details>
        )}

        {offers.length > 0 && (
          <div className="offers">
            {offers.map((offer) => (
              <div key={offer.id} className="offer">
                <div className="field">
                  <label htmlFor={`o-label-${offer.id}`}>Offer</label>
                  <input
                    id={`o-label-${offer.id}`}
                    type="text"
                    value={offer.label}
                    onChange={(e) => updateOffer(offer.id, { label: e.target.value })}
                  />
                  <p className="muted field-hint">{offer.filename ?? "No agreement: figures only"}</p>
                </div>
                <div className="field">
                  <label htmlFor={`o-rate-${offer.id}`}>Rate (%)</label>
                  <input
                    id={`o-rate-${offer.id}`}
                    type="number"
                    step="0.01"
                    min={0}
                    value={offer.annual_rate}
                    onChange={(e) => updateOffer(offer.id, { annual_rate: e.target.value })}
                  />
                </div>
                <div className="field">
                  <label htmlFor={`o-type-${offer.id}`}>Rate type</label>
                  <select
                    id={`o-type-${offer.id}`}
                    value={offer.rate_type}
                    onChange={(e) =>
                      updateOffer(offer.id, { rate_type: e.target.value as RateType })
                    }
                  >
                    <option value="floating">Floating</option>
                    <option value="fixed">Fixed</option>
                    <option value="unknown">Not sure</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor={`o-fees-${offer.id}`}>Fees (₹)</label>
                  <input
                    id={`o-fees-${offer.id}`}
                    type="number"
                    min={0}
                    placeholder={offer.document_id ? "From the agreement" : "0"}
                    value={offer.fees}
                    onChange={(e) => updateOffer(offer.id, { fees: e.target.value })}
                  />
                </div>
                <button
                  type="button"
                  className="ghost remove"
                  aria-label={`Remove ${offer.label}`}
                  onClick={() => setOffers((c) => c.filter((o) => o.id !== offer.id))}
                >
                  Remove
                </button>
              </div>
            ))}
          </div>
        )}

        <div className="row" style={{ marginTop: 16 }}>
          <button type="button" onClick={() => void run()} disabled={!ready || busy}>
            {busy
              ? "Working it out…"
              : offers.length > 1
                ? "Compare and advise me"
                : "Advise me"}
          </button>
          <button
            type="button"
            className="ghost"
            disabled={offers.length >= MAX_OFFERS}
            onClick={() => addOffer(null, null)}
          >
            Add an offer without an agreement
          </button>
          {!ready && (
            <span className="muted">
              {offers.length === 0
                ? "Choose at least one agreement or offer."
                : "Enter the loan amount, tenure, your monthly savings and each offer's rate."}
            </span>
          )}
        </div>
        {error && <p className="error">{error}</p>}
      </section>

      <div ref={results}>
        {report && (
          <section className="panel">
            <h2>Personalised guidance</h2>
            <AdviceReport report={report} narrative={narrative} narrating={narrating} />
          </section>
        )}
      </div>
    </>
  );
}
