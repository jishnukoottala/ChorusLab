"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { formatRemaining } from "@/lib/format";
import type { FollowupInfo, GapPlan } from "@/lib/types";
import { PlanBudget } from "./plan-budget";
import { buttonClass, Card, ErrorMessage, eyebrowClass } from "./ui";

const TICK_MS = 30_000;

/**
 * The gap plan of a follow-up request (ADR-009, A-5): the new questions and their searches, the sections the writer
 * will change or add, and the estimate against the round's own limit. Approve or cancel only: to change it, cancel
 * and ask again, which uses no round.
 */
export function FollowupReview({
  runId,
  plan,
  followup,
  onDecided,
}: {
  runId: string;
  plan: GapPlan;
  followup: FollowupInfo;
  onDecided: () => void;
}) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [skew] = useState(() => (followup.server_time ? Date.parse(followup.server_time) - Date.now() : 0));
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(timer);
  }, []);

  async function decide(action: "approve" | "reject") {
    setBusy(true);
    setError(null);
    try {
      await api.decideFollowup(runId, action);
      onDecided();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  const remaining = followup.expires_at ? Date.parse(followup.expires_at) - (now + skew) : null;
  const n = plan.sub_questions.length;

  return (
    <Card title="Review the follow-up plan" headingId="followup-review-heading">
      <p className={eyebrowClass}>
        Follow-up {followup.round + 1} of {followup.max_rounds}
        {remaining !== null && ` · Expires in ${formatRemaining(remaining)}`}
      </p>
      <p className="mb-3 mt-2 text-sm text-fg-muted">
        {n > 0
          ? `Nothing is searched until you approve. Only these ${n === 1 ? "question is" : `${n} questions are`} researched; the earlier research is reused.`
          : "This needs no new searches: the writer reworks the report from the evidence it already has."}
      </p>
      {n > 0 && (
        <ol className="space-y-3">
          {plan.sub_questions.map((q, index) => (
            <li key={q.id} className="rounded-xl border border-line bg-canvas/40 p-3 text-sm">
              <p className="font-medium">
                New question {index + 1}: {q.question}
              </p>
              <p className="mt-1 text-fg-muted">Searches: {q.search_queries.join("; ")}</p>
            </li>
          ))}
        </ol>
      )}
      <dl className="mt-3 space-y-1 text-sm">
        <div>
          <dt className="inline font-medium">Sections to change: </dt>
          <dd className="inline">{plan.sections_to_change.join("; ") || "none"}</dd>
        </div>
        <div>
          <dt className="inline font-medium">Sections to add: </dt>
          <dd className="inline">{plan.new_sections.join("; ") || "none"}</dd>
        </div>
      </dl>
      {followup.estimate && <PlanBudget estimate={followup.estimate} questions={n} shownQuestions={n} scope="followup" />}
      {error && (
        <div className="mt-3">
          <ErrorMessage>{error}</ErrorMessage>
        </div>
      )}
      <div className="mt-4 flex flex-wrap gap-3">
        <button type="button" disabled={busy} onClick={() => void decide("approve")} className={buttonClass()}>
          Approve and research
        </button>
        <button type="button" disabled={busy} onClick={() => void decide("reject")} className={buttonClass("secondary")}>
          Cancel and keep the report
        </button>
      </div>
    </Card>
  );
}
