"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { emptyOnAllowedSites, isMilestone, isTerminal, sumUsage } from "@/lib/format";
import { useRunEvents } from "@/lib/use-run-events";
import { usePolling } from "@/lib/use-polling";
import { ClaimVerification } from "./claim-verification";
import { EvidencePanel } from "./evidence-panel";
import { FollowupForm } from "./followup-form";
import { FollowupReview } from "./followup-review";
import { PlanReview } from "./plan-review";
import { ReportVersions } from "./report-versions";
import { RunHeader } from "./run-header";
import { RunProgress } from "./run-progress";
import { useRole } from "./role-context";
import { TraceTimeline } from "./trace-timeline";
import { UsagePanel } from "./usage-panel";
import { Card, ErrorMessage, Notice, buttonClass } from "./ui";

const SAFETY_REFRESH_MS = 15_000;

export function RunView({ runId }: { runId: string }) {
  // Bumped when a finished run starts a follow-up round, which re-opens the ended trace stream.
  const [generation, setGeneration] = useState(0);
  const { isAdmin } = useRole();
  const { events, state } = useRunEvents(runId, generation);
  const { data: run, error, stopped, refresh } = usePolling(() => api.getRun(runId), SAFETY_REFRESH_MS);

  // Re-fetch the run whenever the trace reports something that changes what we display.
  const milestoneSeq = useMemo(() => events.findLast(isMilestone)?.seq ?? 0, [events]);
  useEffect(() => {
    if (milestoneSeq > 0) void refresh();
  }, [milestoneSeq, refresh]);

  const [actionError, setActionError] = useState<string | null>(null);
  // Set when the person sends changes to the planner, until the revised plan is back (or the run moves on).
  const [revisingFrom, setRevisingFrom] = useState<number | null>(null);

  if (error && !run) {
    return (
      <>
        <ErrorMessage>Could not load this run: {error.message}</ErrorMessage>
        {stopped && (
          <button type="button" onClick={() => void refresh()} className={`${buttonClass("secondary")} mt-2`}>
            Try again
          </button>
        )}
        <p className="mt-4"><Link href="/" className="text-primary underline">Back to all runs</Link></p>
      </>
    );
  }
  if (!run) return <p className="text-sm text-fg-muted">Loading run…</p>;

  const awaiting = run.status === "awaiting_approval";
  const gapPlan = awaiting ? run.followup?.pending_plan : null;
  // A follow-up round is under way: the report shown is the previous version until the new one is ready.
  const followupRunning = Boolean(run.report_markdown) && (run.status === "running" || run.status === "pending");
  const revising = revisingFrom !== null && !awaiting && !isTerminal(run.status);
  const announcement = revising
    ? "The planner is revising your plan."
    : awaiting && run.review && run.review.round > 0
      ? `Revised plan ready. Plan review ${run.review.round} of ${run.review.max_rounds}.`
      : "";

  const spent =
    isTerminal(run.status) && run.usage
      ? { cost: run.usage.cost_usd, tokens: run.usage.tokens_in + run.usage.tokens_out, steps: run.usage.steps }
      : sumUsage(events);
  // A page whose text looks like instructions to an AI is left out before any model sees it (ADR-006).
  const excludedSources = events.filter((e) => e.type === "source_excluded").length;
  // With an "only these sites" list, a part with no sources is the list's doing: say so and say what to do (ADR-007).
  const emptyParts = run.allow_domains.length > 0 ? emptyOnAllowedSites(events) : 0;

  async function act(action: () => Promise<unknown>) {
    setActionError(null);
    try {
      await action();
      await refresh();
    } catch (e) {
      setActionError((e as Error).message);
    }
  }

  return (
    <>
      <RunHeader run={run} onCancel={() => act(() => api.cancelRun(run.id))} onResume={() => act(() => api.resumeRun(run.id))} />
      {actionError && <div className="mb-4"><ErrorMessage>{actionError}</ErrorMessage></div>}
      <div className="grid gap-8 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div className="space-y-6">
          <p aria-live="polite" className="sr-only">
            {announcement}
          </p>
          {gapPlan && run.followup && (
            <FollowupReview key={run.followup.round} runId={run.id} plan={gapPlan} followup={run.followup} onDecided={() => void refresh()} />
          )}
          {followupRunning && (
            <Notice>A follow-up is being researched. The report below is the previous version until the new one is ready.</Notice>
          )}
          {awaiting && run.plan && run.review && (
            <PlanReview
              key={run.review.round}
              runId={run.id}
              plan={run.plan}
              review={run.review}
              onDecided={(action) => {
                setRevisingFrom(action === "revise" ? (run.review?.round ?? 0) : null);
                void refresh();
              }}
            />
          )}
          {revising && (
            <Card title="The planner is revising your plan" headingId="plan-revising-heading">
              <p className="text-sm text-fg-muted">The revised plan comes back here for you to review. Nothing is researched yet.</p>
            </Card>
          )}
          {run.status === "expired" && (
            <Notice>
              This plan was not approved within 24 hours, so the run expired and nothing was researched.{" "}
              <Link href="/" className="underline">
                Start a new run
              </Link>{" "}
              to try again.
            </Notice>
          )}
          {run.error && run.status === "budget_exceeded" && (
            <Card title="Why this run stopped" headingId="error-heading">
              <Notice>{run.error}</Notice>
            </Card>
          )}
          {run.error && run.status !== "budget_exceeded" && (
            <Card title="What went wrong" headingId="error-heading">
              <ErrorMessage>{run.error}</ErrorMessage>
            </Card>
          )}
          {run.report_markdown && run.result?.assessment && <EvidencePanel result={run.result} />}
          {run.report_markdown && (
            <ReportVersions
              runId={run.id}
              markdown={run.report_markdown}
              versions={run.versions}
              newClaims={run.result?.new_claims?.length ?? 0}
              intent={run.intent}
            />
          )}
          {run.report_markdown && run.followup?.can_request && (
            <FollowupForm
              key={run.followup.round}
              runId={run.id}
              followup={run.followup}
              onSent={() => {
                setGeneration((g) => g + 1);
                void refresh();
              }}
            />
          )}
          {run.report_markdown && run.followup && !run.followup.can_request && run.followup.round >= run.followup.max_rounds && isTerminal(run.status) && (
            <p className="text-sm text-fg-muted">
              This run has used its {run.followup.max_rounds} follow-ups.{" "}
              <Link href="/" className="underline">
                Start a new run
              </Link>{" "}
              to research further.
            </p>
          )}
          {excludedSources > 0 && (
            <Notice>
              {excludedSources} source{excludedSources === 1 ? " was" : "s were"} left out because the text looked like instructions to an
              AI. None of it was shown to the AI.{isAdmin && " The trace lists each one with the matching text."}
            </Notice>
          )}
          {emptyParts > 0 && (
            <Notice>
              {emptyParts} part{emptyParts === 1 ? "" : "s"} of this research found nothing on your allowed sites ({run.allow_domains.join(", ")}).
              The rest of the web was not used. To widen the search,{" "}
              <Link href="/" className="underline">
                start a new run
              </Link>{" "}
              with more sites, or none.
            </Notice>
          )}
          {!run.report_markdown && !run.error && !awaiting && !revising && run.status !== "expired" && (
            <Card title="Report" headingId="pending-report-heading">
              <p className="text-sm text-fg-muted">The report appears here once the writer and critic are done.</p>
            </Card>
          )}
        </div>
        <div className="space-y-6">
          {run.result && <ClaimVerification result={run.result} />}
          {/* Usage and the full trace are the admin's (ADR-011); a user sees the current step in plain words. */}
          {isAdmin && run.limits && <UsagePanel spent={spent} limits={run.limits} />}
          {isAdmin ? (
            <TraceTimeline events={events} state={state} />
          ) : (
            <RunProgress events={events} status={run.status} questions={run.plan?.sub_questions.length ?? 0} />
          )}
        </div>
      </div>
    </>
  );
}
