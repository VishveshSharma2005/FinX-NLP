/**
 * Talking to the FinX API.
 *
 * The chat endpoint streams Server-Sent Events rather than returning a single
 * response, so this parses the stream by hand. `EventSource` cannot be used
 * because the request is a POST carrying the question and the document it is
 * about.
 */

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export type Citation = {
  n: number;
  chunk_id: string;
  source: "user_document" | "rbi_corpus";
  document_id: string;
  version: number;
  clause_number: string | null;
  page: number | null;
  title: string | null;
  circular_id: string | null;
  source_url: string | null;
  text: string;
  score: number;
  confidence: number;
};

export type ChatMeta = {
  /** "advice" when the question was a personal decision rather than about the text. */
  mode?: "advice";
  document_id: string;
  version: number;
  title: string;
  confidence: number;
  threshold?: number;
  considered: number;
  provider: string;
  model: string;
};

export type Fallback = {
  notice: string;
  reason: string;
  explanation: string;
  advisor: string;
  explanation_source: string;
  filtered_out: number;
};

export type CoverageGap = {
  superseded_by: string;
  effective_from: string;
  missing_circulars: string[];
  message: string;
};

export type UploadResult = {
  document_id: string;
  version: number;
  title: string;
  kind: string;
  clause_count: number;
  chunks_written: number;
  embeddings_computed: number;
  embeddings_reused: number;
  reuse_percent: number;
  warnings: string[];
  summary: string;
};

export async function uploadDocument(file: File): Promise<UploadResult> {
  const body = new FormData();
  body.append("file", file);

  const response = await fetch(`${API_BASE}/documents`, {
    method: "POST",
    body,
  });

  if (!response.ok) {
    const detail = await response
      .json()
      .then((d) => d.detail as string)
      .catch(() => response.statusText);
    throw new Error(detail || "Upload failed");
  }
  return response.json();
}

export type ChatHandlers = {
  onMeta?: (meta: ChatMeta) => void;
  onCitations?: (citations: Citation[]) => void;
  onDelta?: (text: string) => void;
  /** The hosted model failed; the draft so far is void and a fallback is answering. */
  onDegraded?: (payload: { reason: string; provider: string; message: string }) => void;
  onVerified?: (payload: {
    text: string;
    stripped: string[];
    fully_grounded?: boolean;
  }) => void;
  /** Below the evidence gate: no confident answer, and no citations follow. */
  onFallback?: (fallback: Fallback) => void;
  /** Above the gate, but the regulation that governed this loan is not held. */
  onCoverage?: (gaps: CoverageGap[]) => void;
  /** A personal decision question: figures, verdict and quoted charges. */
  onAdvice?: (advice: Advice) => void;
  /** The model-written summary of that advice, checked against its facts. */
  onAdviceNarrative?: (narrative: Narrative) => void;
  onError?: (message: string) => void;
  onDone?: () => void;
};

/**
 * POST a question and dispatch each SSE event as it arrives.
 *
 * Events are separated by a blank line, so the buffer is split on "\n\n" and
 * any trailing partial event is kept for the next chunk.
 */
export async function askQuestion(
  question: string,
  documentId: string,
  version: number | null,
  handlers: ChatHandlers,
  signal?: AbortSignal,
  personal?: PersonalContext,
): Promise<void> {
  const response = await fetch(`${API_BASE}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      question,
      document_id: documentId,
      version: version ?? undefined,
      profile: personal?.profile,
      loan: personal?.loan,
    }),
    signal,
  });

  if (!response.ok || !response.body) {
    const detail = await response
      .json()
      .then((d) => d.detail as string)
      .catch(() => response.statusText);
    handlers.onError?.(detail || "The request failed");
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() ?? "";

    for (const block of blocks) {
      if (!block.trim()) continue;

      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7).trim();
        else if (line.startsWith("data: ")) data.push(line.slice(6));
      }
      if (!data.length) continue;

      let payload: unknown;
      try {
        payload = JSON.parse(data.join("\n"));
      } catch {
        continue;
      }

      switch (event) {
        case "meta":
          handlers.onMeta?.(payload as ChatMeta);
          break;
        case "citations":
          handlers.onCitations?.(payload as Citation[]);
          break;
        case "delta":
          handlers.onDelta?.((payload as { text: string }).text);
          break;
        case "degraded":
          handlers.onDegraded?.(
            payload as { reason: string; provider: string; message: string },
          );
          break;
        case "verified":
          handlers.onVerified?.(
            payload as { text: string; stripped: string[]; fully_grounded?: boolean },
          );
          break;
        case "fallback":
          handlers.onFallback?.(payload as Fallback);
          break;
        case "coverage":
          handlers.onCoverage?.(payload as CoverageGap[]);
          break;
        case "advice":
          handlers.onAdvice?.(payload as Advice);
          break;
        case "advice_narrative":
          handlers.onAdviceNarrative?.(payload as Narrative);
          break;
        case "error":
          handlers.onError?.((payload as { message: string }).message);
          break;
        case "done":
          handlers.onDone?.();
          break;
      }
    }
  }
}

// --- Personalised guidance ---------------------------------------------------

/** The borrower's own figures. Every field optional; monthly amounts in rupees. */
export type BorrowerProfile = {
  monthly_savings?: number | null;
  monthly_income?: number | null;
  monthly_expenses?: number | null;
  existing_emis?: number;
  emergency_months?: number | null;
  emergency_fund?: number | null;
};

export type RateType = "fixed" | "floating" | "unknown";

/** The loan being weighed, as entered on the dashboard. */
export type LoanPlan = {
  principal?: number | null;
  annual_rate?: number | null;
  months?: number | null;
  fees?: number | null;
  rate_type?: RateType;
};

export type PersonalContext = { profile: BorrowerProfile; loan: LoanPlan };

export type Tone = "good" | "info" | "warn" | "bad";

export type TermExcerpt = {
  clause_number: string | null;
  heading: string | null;
  page: number;
  quote: string;
  headline: string | null;
};

export type KeyTerm = {
  key: string;
  label: string;
  why: string;
  found: boolean;
  headline: string | null;
  percent: number | null;
  is_zero: boolean;
  unilateral: boolean;
  excerpts: TermExcerpt[];
};

export type Affordability = {
  principal: number;
  annual_rate: number;
  months: number;
  fees: number;
  emi: number;
  total_interest: number;
  total_cost: number;
  savings: number | null;
  share_of_savings: number | null;
  left_after_emi: number | null;
  foir: number | null;
  stress_rate: number;
  stress_emi: number;
  stress_share: number | null;
  reserve_months: number | null;
  reserve_basis: string;
  level: "comfortable" | "manageable" | "stretched" | "unaffordable" | "unknown";
  verdict: string;
  points: { tone: Tone; text: string }[];
  plan: {
    extra_per_month: number;
    months_to_close: number;
    months_saved: number;
    interest_saved: number;
  } | null;
};

export type Flag = { tone: Tone; text: string; term: string | null; source_url: string | null };

export type OptionReport = {
  label: string;
  document: {
    document_id: string;
    version: number;
    title: string;
    filename: string;
    loan_type: string | null;
    lender_class: string | null;
  } | null;
  rate_type: RateType;
  fee_source: string;
  affordability: Affordability;
  terms: KeyTerm[];
  exit_cost: { after_months: number; outstanding: number; percent: number; charge: number } | null;
  flags: Flag[];
};

export type AdviceReport = {
  principal: number;
  months: number;
  options: OptionReport[];
  ranking: string[];
  best: string;
  best_index: number;
  verdict: { level: Affordability["level"]; text: string };
  comparison: string[];
  guidance: { tone: Tone; text: string }[];
  facts: string[];
  disclaimer: string;
};

export type Narrative = {
  text: string;
  stripped: string[];
  provider: string;
  error: string | null;
  facts: string[];
};

/** What the chat sends for a personal "should I take this loan?" question. */
export type Advice = {
  understood: string[];
  used_saved: string[];
  missing: string[];
  report: AdviceReport | null;
  terms: KeyTerm[];
  disclaimer: string;
};

export type LibraryEntry = {
  filename: string;
  source: "sample" | "uploaded";
  lender: string | null;
  real_bank_document: boolean;
  size_bytes: number | null;
  slow: boolean;
  document_id: string | null;
  version: number | null;
  title: string | null;
  loan_type: string | null;
};

export type OfferInput = {
  label?: string | null;
  document_id?: string | null;
  version?: number | null;
  annual_rate: number;
  fees?: number | null;
  rate_type: RateType;
};

export type AssessBody = {
  principal: number;
  months: number;
  profile: BorrowerProfile;
  options: OfferInput[];
  question?: string;
};

async function postJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const detail = await response
      .json()
      .then((d) =>
        typeof d.detail === "string" ? d.detail : JSON.stringify(d.detail ?? d),
      )
      .catch(() => response.statusText);
    throw new Error(detail || `The request failed (${response.status})`);
  }
  return response.json();
}

export async function listLibrary(): Promise<LibraryEntry[]> {
  const response = await fetch(`${API_BASE}/advisor/library`);
  if (!response.ok) throw new Error(`The library returned ${response.status}`);
  return response.json();
}

export const ingestSample = (filename: string) =>
  postJson<UploadResult>("/advisor/library/ingest", { filename });

export const assessOffers = (body: AssessBody, signal?: AbortSignal) =>
  postJson<AdviceReport>("/advisor/assess", body, signal);

export const narrateOffers = (body: AssessBody, signal?: AbortSignal) =>
  postJson<Narrative & { model: string }>("/advisor/narrate", body, signal);
