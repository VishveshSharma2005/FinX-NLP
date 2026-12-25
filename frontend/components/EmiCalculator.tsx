"use client";

/**
 * The EMI and true-cost calculator.
 *
 * Every figure here is computed by `app/risk/emi.py` on the server, not in this
 * file and not by a language model. That is the project's rule: a model may
 * explain a number, never produce one. Doing the arithmetic in the browser
 * would have been quicker and would have quietly broken it.
 *
 * The point it makes is "true cost", not the headline rate: fees and financed
 * insurance are what turn a cheaper-looking loan into a dearer one.
 */

import { useCallback, useEffect, useState } from "react";
import { API_BASE } from "@/lib/api";

type EmiResult = {
  principal: number;
  annual_rate: number;
  months: number;
  emi: number;
  total_payable: number;
  total_interest: number;
  fees: number;
  total_cost: number;
};

const rupees = (value: number) => `₹${Math.round(value).toLocaleString("en-IN")}`;

// The sample home loan, so the tab opens on something meaningful.
const DEFAULTS = { principal: 5000000, rate: 8.35, months: 240, fees: 233000 };

export default function EmiCalculator() {
  const [principal, setPrincipal] = useState(DEFAULTS.principal);
  const [rate, setRate] = useState(DEFAULTS.rate);
  const [months, setMonths] = useState(DEFAULTS.months);
  const [fees, setFees] = useState(DEFAULTS.fees);
  const [result, setResult] = useState<EmiResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const calculate = useCallback(async () => {
    setError(null);
    try {
      const response = await fetch(`${API_BASE}/calculator/emi`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ principal, annual_rate: rate, months, fees }),
      });
      if (!response.ok) throw new Error(`The calculator returned ${response.status}`);
      setResult(await response.json());
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  }, [principal, rate, months, fees]);

  useEffect(() => {
    void calculate();
  }, [calculate]);

  const years = (months / 12).toFixed(months % 12 === 0 ? 0 : 1);

  return (
    <section className="panel">
      <h2>EMI and true cost</h2>

      <div className="calc-grid">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void calculate();
          }}
        >
          <div className="field">
            <label htmlFor="principal">Loan amount (₹)</label>
            <input
              id="principal"
              type="number"
              min={1}
              value={principal}
              onChange={(e) => setPrincipal(Number(e.target.value))}
            />
          </div>
          <div className="field">
            <label htmlFor="rate">Interest rate (% per year)</label>
            <input
              id="rate"
              type="number"
              step="0.01"
              min={0}
              value={rate}
              onChange={(e) => setRate(Number(e.target.value))}
            />
          </div>
          <div className="field">
            <label htmlFor="months">Tenure (months)</label>
            <input
              id="months"
              type="number"
              min={1}
              value={months}
              onChange={(e) => setMonths(Number(e.target.value))}
            />
            <p className="muted" style={{ marginTop: 4 }}>
              {years} year{years === "1" ? "" : "s"}
            </p>
          </div>
          <div className="field">
            <label htmlFor="fees">Fees and financed insurance (₹)</label>
            <input
              id="fees"
              type="number"
              min={0}
              value={fees}
              onChange={(e) => setFees(Number(e.target.value))}
            />
            <p className="muted" style={{ marginTop: 4 }}>
              Processing, legal, documentation, credit-life premium.
            </p>
          </div>
          <button type="submit">Recalculate</button>
        </form>

        <div>
          {error && <p className="error">{error}</p>}

          {result && (
            <>
              <div className="headline">
                <div className="label">Monthly instalment</div>
                <div className="figure">{rupees(result.emi)}</div>
              </div>

              <table>
                <thead>
                  <tr>
                    <th>What you pay</th>
                    <th style={{ textAlign: "right" }}>Amount</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>Amount borrowed</td>
                    <td className="num">{rupees(result.principal)}</td>
                  </tr>
                  <tr>
                    <td>Interest over {result.months} months</td>
                    <td className="num">{rupees(result.total_interest)}</td>
                  </tr>
                  <tr>
                    <td>Fees and financed insurance</td>
                    <td className="num">{rupees(result.fees)}</td>
                  </tr>
                  <tr className="total">
                    <td>True cost of this loan</td>
                    <td className="num">{rupees(result.total_cost)}</td>
                  </tr>
                </tbody>
              </table>

              <p className="footnote">
                You repay {rupees(result.total_cost)} on {rupees(result.principal)} borrowed —{" "}
                {((result.total_cost / result.principal - 1) * 100).toFixed(0)}% more than the
                amount itself. Computed on the server by <code>app/risk/emi.py</code>, on a
                monthly reducing balance. No language model is involved in any figure here.
              </p>
            </>
          )}
        </div>
      </div>
    </section>
  );
}
