"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { ResearchPlan } from "@/lib/types";
import { buttonClass, Card, ErrorMessage, fieldClass } from "./ui";

/** Human-in-the-loop gate: edit or drop sub-questions, then approve; or reject the whole run. */
export function PlanReview({ runId, plan, onDecided }: { runId: string; plan: ResearchPlan; onDecided: () => void }) {
  const [questions, setQuestions] = useState(plan.sub_questions.map((q) => ({ ...q, included: true })));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const included = questions.filter((q) => q.included && q.question.trim());

  async function decide(approved: boolean) {
    setBusy(true);
    setError(null);
    try {
      const edited: ResearchPlan = {
        report_outline: plan.report_outline,
        sub_questions: included.map((q) => ({
          id: q.id,
          question: q.question.trim(),
          search_queries: q.search_queries,
          rationale: q.rationale,
        })),
      };
      await api.approvePlan(runId, approved, approved ? edited : undefined);
      onDecided();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  const update = (index: number, change: Partial<(typeof questions)[number]>) =>
    setQuestions((qs) => qs.map((q, i) => (i === index ? { ...q, ...change } : q)));

  return (
    <Card title="Review the research plan" headingId="plan-review-heading">
      <p className="mb-4 text-sm text-fg-muted">
        The planner split your topic into these sub-questions. Edit the wording, untick any you don&apos;t want researched, then approve.
      </p>
      <ul className="space-y-4">
        {questions.map((q, index) => (
          <li key={q.id} className="rounded-md border border-line p-3">
            <label className="mb-2 flex min-h-6 items-center gap-2 text-sm font-medium">
              <input type="checkbox" checked={q.included} onChange={(e) => update(index, { included: e.target.checked })} />
              Research {q.id}
            </label>
            <label htmlFor={`question-${q.id}`} className="sr-only">
              Question {q.id}
            </label>
            <textarea
              id={`question-${q.id}`}
              rows={2}
              value={q.question}
              disabled={!q.included}
              onChange={(e) => update(index, { question: e.target.value })}
              className={fieldClass}
            />
            <p className="mt-1 text-xs text-fg-muted">Why: {q.rationale}</p>
            <p className="text-xs text-fg-muted">Searches: {q.search_queries.join(" · ")}</p>
          </li>
        ))}
      </ul>
      {error && <div className="mt-3"><ErrorMessage>{error}</ErrorMessage></div>}
      <div className="mt-4 flex flex-wrap gap-3">
        <button type="button" disabled={busy || included.length === 0} onClick={() => decide(true)} className={buttonClass()}>
          Approve and start research
        </button>
        <button type="button" disabled={busy} onClick={() => decide(false)} className={buttonClass("danger")}>
          Reject and stop
        </button>
      </div>
    </Card>
  );
}
