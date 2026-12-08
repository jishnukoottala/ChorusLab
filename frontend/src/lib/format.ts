import { TERMINAL_STATUSES, type RunStatus, type TraceEvent, type Verdict } from "./types";

export const isTerminal = (status: RunStatus): boolean => (TERMINAL_STATUSES as readonly string[]).includes(status);

/** Status label + colour classes. The label is always shown, so colour is never the only cue. */
/** One tinted-pill recipe per tone (dark theme): 10% fill, light text, 40% ring. Keeps the palette in one place. */
export const TONE = {
  neutral: "bg-slate-400/10 text-slate-300 ring-slate-400/40",
  info: "bg-primary/10 text-primary ring-primary/40",
  good: "bg-accent/10 text-accent ring-accent/40",
  warn: "bg-amber-400/10 text-amber-300 ring-amber-400/40",
  caution: "bg-yellow-400/10 text-yellow-300 ring-yellow-400/40",
  bad: "bg-red-400/10 text-red-300 ring-red-400/40",
  limit: "bg-orange-400/10 text-orange-300 ring-orange-400/40",
  paused: "bg-purple-400/10 text-purple-300 ring-purple-400/40",
} as const;

export const STATUS_META: Record<RunStatus, { label: string; classes: string }> = {
  pending: { label: "Queued", classes: TONE.neutral },
  running: { label: "Running", classes: TONE.info },
  awaiting_approval: { label: "Needs your approval", classes: TONE.warn },
  completed: { label: "Completed", classes: TONE.good },
  completed_with_warnings: { label: "Completed with warnings", classes: TONE.caution },
  failed: { label: "Failed", classes: TONE.bad },
  cancelled: { label: "Cancelled", classes: TONE.neutral },
  budget_exceeded: { label: "Budget exceeded", classes: TONE.limit },
  interrupted: { label: "Interrupted (resumable)", classes: TONE.paused },
};

export const VERDICT_META: Record<Verdict, { label: string; classes: string }> = {
  supported: { label: "Supported", classes: TONE.good },
  unsupported: { label: "Unsupported", classes: TONE.bad },
  insufficient_evidence: { label: "Insufficient evidence", classes: TONE.warn },
};

export const formatCost = (usd: number): string => `$${usd.toFixed(usd < 0.1 ? 4 : 2)}`;
export const formatTokens = (n: number): string => n.toLocaleString("en-US");

export function formatTime(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour12: false });
}

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

const num = (value: unknown): number => (typeof value === "number" ? value : 0);
const str = (value: unknown): string => (typeof value === "string" ? value : "");

/** One human sentence per trace event; unknown types fall back to their raw name. */
export function describeEvent(event: TraceEvent): string {
  const p = event.payload;
  switch (event.type) {
    case "run_started":
      return p.resumed ? "Run resumed" : `Run started (${str(p.mode)} agent)`;
    case "run_finished":
      return `Run finished: ${str(p.status).replaceAll("_", " ")}`;
    case "run_paused":
      return "Run paused (can be resumed)";
    case "node_started":
      return `${str(p.node)} started`;
    case "node_finished":
      return `${str(p.node)} finished`;
    case "plan_created":
      return `Plan created with ${(p.plan as { sub_questions?: unknown[] } | undefined)?.sub_questions?.length ?? 0} sub-questions`;
    case "awaiting_approval":
      return "Waiting for you to approve the plan";
    case "plan_approved":
      return p.edited ? "Plan approved (with your edits)" : "Plan approved";
    case "research_notes":
      return `Researched ${str(p.sub_question)}: ${num(p.sources)} sources, ${num(p.evidence)} evidence quotes`;
    case "evidence_filtered":
      return `Dropped ${num(p.dropped)} unverifiable quotes for ${str(p.sub_question)}`;
    case "source_excluded":
      return `Left out a source for ${str(p.sub_question)}: its text looked like instructions to an AI`;
    case "domain_filtered":
      return `Skipped ${num(p.count)} result${p.count === 1 ? "" : "s"} for ${str(p.sub_question)} (${(p.reasons as string[] | undefined)?.join(", ") ?? "site rules"})`;
    case "draft_written":
      return `Draft ${num(p.revision) + 1} written: ${num(p.claims)} claims`;
    case "critic_verdicts":
      return `Critic checked ${num(p.total)} claims: ${num(p.supported)} supported, ${num(p.unsupported)} unsupported, ${num(p.insufficient_evidence)} lacking evidence`;
    case "llm_call":
      return `${str(p.purpose)} via ${str(p.model)} (${num(p.latency_ms)} ms)`;
    case "llm_failover":
      return `${str(p.from)} failed (${str(p.error_kind)}), switching to ${str(p.to)}`;
    case "tool_call":
      return `${str(p.tool)} ${p.ok ? "succeeded" : `failed: ${str(p.error)}`}`;
    case "agent_error":
      return `Researcher error on ${str(p.sub_question)}: ${str(p.error)}`;
    default:
      return event.type.replaceAll("_", " ");
  }
}

/** "a.com, b.com\nc.org" -> ["a.com", "b.com", "c.org"]. The server decides what is a valid domain. */
export const parseDomains = (text: string): string[] => text.split(/[\s,;]+/).filter(Boolean);

/** Research parts that found nothing because of the person's "only these sites" list. */
export const emptyOnAllowedSites = (events: TraceEvent[]): number =>
  events.filter((e) => e.type === "research_notes" && e.payload.sources === 0).length;

/** Event types that change what the run page shows, so the page re-fetches the run. */
const MILESTONES = new Set(["run_started", "plan_created", "awaiting_approval", "plan_approved", "draft_written", "run_finished", "run_paused"]);
export const isMilestone = (event: TraceEvent): boolean => MILESTONES.has(event.type);

export const isProblem = (event: TraceEvent): boolean =>
  event.type === "llm_failover" || event.type === "agent_error" || (event.type === "tool_call" && event.payload.ok === false);

/**
 * The run row only gets its totals at the end, so live usage is summed from the trace.
 * The backend counts one step per graph node; the single agent has no nodes, so it counts
 * one step per LLM call (we mirror that so the number doesn't jump when the run finishes).
 */
export function sumUsage(events: TraceEvent[]) {
  const count = (type: string) => events.filter((e) => e.type === type).length;
  const nodes = count("node_started");
  return {
    tokens: events.reduce((sum, e) => sum + e.tokens_in + e.tokens_out, 0),
    cost: events.reduce((sum, e) => sum + e.cost_usd, 0),
    steps: nodes > 0 ? nodes : count("llm_call"),
  };
}
