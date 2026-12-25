"use client";

/**
 * The shell: a masthead, three tabs, and whichever panel is open.
 *
 * Tabs rather than routes, so switching back to the chat keeps the conversation
 * and the uploaded document. Every panel stays mounted and is only hidden, for
 * the same reason. The calculator is deliberately separate from the chat: one
 * answers from a document, the other computes from numbers you type, and
 * blurring the two would make it unclear which figures came from where.
 *
 * The borrower's own figures live here, above the tabs, because two panels use
 * them: Compare & advise, where they are entered, and the chat, which answers
 * "should I take this loan?" with them.
 */

import { useCallback, useEffect, useState } from "react";
import AdvisorPanel from "@/components/AdvisorPanel";
import ChatPanel from "@/components/ChatPanel";
import EmiCalculator from "@/components/EmiCalculator";
import type { PersonalContext } from "@/lib/api";

type Tab = "chat" | "advisor" | "calculator";

const TABS: { id: Tab; label: string }[] = [
  { id: "chat", label: "Read my agreement" },
  { id: "advisor", label: "Compare & advise" },
  { id: "calculator", label: "EMI & true cost" },
];

const STORAGE_KEY = "finx.personal.v1";

// The borrower's example, so the tab opens on something meaningful.
const DEFAULT_PERSONAL: PersonalContext = {
  profile: { monthly_savings: 40000, emergency_months: 10, existing_emis: 0 },
  loan: { principal: 1000000, annual_rate: 10, months: 60, rate_type: "floating" },
};

export default function Home() {
  const [tab, setTab] = useState<Tab>("chat");
  const [personal, setPersonal] = useState<PersonalContext>(DEFAULT_PERSONAL);

  // Remembered per browser only, and optional: storage can be blocked.
  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(STORAGE_KEY);
      if (saved) setPersonal({ ...DEFAULT_PERSONAL, ...JSON.parse(saved) });
    } catch {
      /* private window or blocked storage: the defaults stand */
    }
  }, []);

  const updatePersonal = useCallback((next: PersonalContext) => {
    setPersonal(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch {
      /* not remembered, still used for this visit */
    }
  }, []);

  return (
    <>
      <header className="masthead">
        <div className="masthead-inner">
          <div className="wordmark">
            <h1>FinX</h1>
            <span className="tagline">
              From 40 pages of fine print to one evidence-backed decision
            </span>
          </div>
          <nav>
            {TABS.map(({ id, label }) => (
              <button
                key={id}
                type="button"
                onClick={() => setTab(id)}
                aria-current={tab === id ? "page" : undefined}
              >
                {label}
              </button>
            ))}
          </nav>
        </div>
      </header>

      <main className="wrap">
        <div className="tab" hidden={tab !== "chat"}>
          <ChatPanel personal={personal} onOpenAdvisor={() => setTab("advisor")} />
        </div>
        <div className="tab" hidden={tab !== "advisor"}>
          <AdvisorPanel personal={personal} onPersonalChange={updatePersonal} />
        </div>
        <div className="tab" hidden={tab !== "calculator"}>
          <EmiCalculator />
        </div>
      </main>
    </>
  );
}
