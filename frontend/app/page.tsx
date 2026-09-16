"use client";

/**
 * The shell: a masthead, two tabs, and whichever panel is open.
 *
 * Tabs rather than routes, so switching back to the chat keeps the conversation
 * and the uploaded document. The calculator is deliberately separate from the
 * chat: one answers from a document, the other computes from numbers you type,
 * and blurring the two would make it unclear which figures came from where.
 */

import { useState } from "react";
import ChatPanel from "@/components/ChatPanel";
import EmiCalculator from "@/components/EmiCalculator";

type Tab = "chat" | "calculator";

const TABS: { id: Tab; label: string }[] = [
  { id: "chat", label: "Read my agreement" },
  { id: "calculator", label: "EMI & true cost" },
];

export default function Home() {
  const [tab, setTab] = useState<Tab>("chat");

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
        {tab === "chat" ? <ChatPanel /> : <EmiCalculator />}
      </main>
    </>
  );
}
