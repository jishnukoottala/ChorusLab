import { isTerminal } from "@/lib/format";
import type { RunStatus, TraceEvent } from "@/lib/types";
import { Card } from "./ui";

/**
 * What a regular user sees in place of the live trace (ADR-011): the step the run is on, in plain words. Built from
 * the progress events the server lets a user see (`api/user_views.py`), never from model, cost or search detail.
 */
const STEPS: Record<string, string> = {
  plan_node: "Planning the research",
  replan_node: "Revising the plan with your changes",
  followup_plan_node: "Planning the follow-up",
  research_node: "Searching the web and reading sources",
  write_node: "Writing the report",
  critic_node: "Checking every claim against its source",
  verify_node: "Checking the report answers your questions",
  finalize_node: "Finishing the report",
};

export function currentStep(events: TraceEvent[], status: RunStatus, questions: number): string {
  if (status === "awaiting_approval") return "Waiting for you to review the plan";
  if (isTerminal(status)) return "Finished";
  const started = events.findLast((e) => e.type === "node_started");
  const node = typeof started?.payload.node === "string" ? started.payload.node : "";
  if (node === "research_node" && questions > 0) {
    const done = Math.min(questions, events.filter((e) => e.type === "research_notes").length);
    return `${STEPS[node]} (${done} of ${questions} questions done)`;
  }
  return STEPS[node] ?? "Starting";
}

export function RunProgress({ events, status, questions }: { events: TraceEvent[]; status: RunStatus; questions: number }) {
  return (
    <Card title="Progress" headingId="progress-heading">
      <p aria-live="polite" className="text-sm">
        {currentStep(events, status, questions)}
      </p>
    </Card>
  );
}
