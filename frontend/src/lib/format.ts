import { TERMINAL_STATUSES, type PlanEstimate, type RunStatus, type TraceEvent, type Verdict } from "./types";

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
  expired: { label: "Plan expired", classes: TONE.neutral },
};

export const VERDICT_META: Record<Verdict, { label: string; classes: string }> = {
  supported: { label: "Supported", classes: TONE.good },
  unsupported: { label: "Unsupported", classes: TONE.bad },
  insufficient_evidence: { label: "Insufficient evidence", classes: TONE.warn },
};

/** Cents where that is exact or the amount is $0.10 or more; four places otherwise (so $0.006 is not "$0.01"). */
export const formatCost = (usd: number): string => `$${usd.toFixed(usd >= 0.1 || Math.round(usd * 100) / 100 === usd ? 2 : 4)}`;
/** Credits for users (ADR-011): 1 credit = 1 US cent, shown as whole credits where they are whole. */
export const formatCredits = (credits: number): string => {
  const shown = Number.isInteger(credits) ? String(credits) : credits.toFixed(1);
  return `${shown} credit${credits === 1 ? "" : "s"}`;
};

/** An amount in whichever unit the server sent: USD for the admin, credits for a user. */
export type Unit = "usd" | "credits";
export const formatAmount = (value: number, unit: Unit): string => (unit === "usd" ? formatCost(value) : formatCredits(value));

/** A plan estimate as plain numbers and the unit they are in. */
export function estimateAmounts(e: PlanEstimate) {
  if ("typical_usd" in e) {
    return { unit: "usd" as Unit, typical: e.typical_usd, high: e.high_usd, perQuestion: e.per_question_usd, spent: e.spent_usd, cap: e.cap_usd };
  }
  return {
    unit: "credits" as Unit,
    typical: e.typical_credits,
    high: e.high_credits,
    perQuestion: e.per_question_credits,
    spent: e.spent_credits,
    cap: e.cap_credits,
  };
}

/** A follow-up round's own limit, in whichever unit the server sent. */
export const followupCap = (f: { cap_usd?: number; cap_credits?: number }): string =>
  f.cap_credits !== undefined ? formatCredits(f.cap_credits) : formatCost(f.cap_usd ?? 0);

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
      return p.kind === "followup" ? "Waiting for you to approve the follow-up plan" : "Waiting for you to approve the plan";
    case "followup_requested":
      return `Follow-up ${num(p.round)} requested`;
    case "followup_planned":
      return `Follow-up plan ready: ${(p.followup_plan as { sub_questions?: unknown[] } | undefined)?.sub_questions?.length ?? 0} new questions`;
    case "followup_approved":
      return `Follow-up ${num(p.round)} approved`;
    case "followup_rejected":
    case "followup_cancelled":
      return "Follow-up plan cancelled: the report is unchanged";
    case "followup_expired":
      return "The follow-up plan was not approved in time: the report is unchanged";
    case "plan_approved":
      return num(p.rounds) > 0 ? `Plan approved after ${num(p.rounds)} planner round${p.rounds === 1 ? "" : "s"}` : "Plan approved";
    case "plan_revised":
      return `Planner revised the plan (round ${num(p.round)}): ${(p.updated as string[] | undefined)?.length ?? 0} questions updated, ${num(p.dropped)} removed`;
    case "plan_expired":
      return "The plan was not approved in time and expired";
    case "budget_stopped":
      return `Stopped at a limit: ${str(p.detail)}`;
    case "research_notes":
      return `Researched ${str(p.sub_question)}: ${num(p.sources)} sources, ${num(p.evidence)} evidence quotes`;
    case "evidence_filtered":
      return `Dropped ${num(p.dropped)} unverifiable quotes for ${str(p.sub_question)}`;
    case "source_excluded":
      return `Left out a source for ${str(p.sub_question)}: its text looked like instructions to an AI`;
    case "domain_filtered":
      return `Skipped ${num(p.count)} result${p.count === 1 ? "" : "s"} for ${str(p.sub_question)} (${(p.reasons as string[] | undefined)?.join(", ") ?? "site rules"})`;
    case "draft_written":
      return p.followup_round
        ? `Report revised for follow-up ${num(p.followup_round)}: ${num(p.claims)} claims`
        : `Draft ${num(p.revision) + 1} written: ${num(p.claims)} claims`;
    case "critic_verdicts":
      return `Critic checked ${num(p.total)} claims: ${num(p.supported)} supported, ${num(p.unsupported)} unsupported, ${num(p.insufficient_evidence)} lacking evidence`;
    case "llm_call":
      return `${str(p.purpose)}${p.sub_question ? ` for ${str(p.sub_question)}` : ""} via ${str(p.model)} (${num(p.latency_ms)} ms)`;
    case "llm_retry":
      return `${str(p.provider)} did not answer (${str(p.error_kind)}), retrying ${str(p.purpose)} in ${num(p.wait_ms)} ms`;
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

/** Only http(s) addresses become links (the same rule the report renderer applies). */
export function webUrl(url: string): URL | null {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed : null;
  } catch {
    return null;
  }
}

/** "www.example.com" -> "example.com": the site name a person recognises. */
export const siteName = (url: URL): string => url.hostname.replace(/^www\./, "");

/** "Expires in 23 h 58 m" style remaining time; never negative. */
export function formatRemaining(ms: number): string {
  const minutes = Math.max(0, Math.floor(ms / 60_000));
  const hours = Math.floor(minutes / 60);
  return hours > 0 ? `${hours} h ${minutes % 60} m` : `${minutes} m`;
}

/** "a.com, b.com\nc.org" -> ["a.com", "b.com", "c.org"]. The server decides what is a valid domain. */
export const parseDomains = (text: string): string[] => text.split(/[\s,;]+/).filter(Boolean);

/** Research parts that found nothing because of the person's "only these sites" list. */
export const emptyOnAllowedSites = (events: TraceEvent[]): number =>
  events.filter((e) => e.type === "research_notes" && e.payload.sources === 0).length;

/** Event types that change what the run page shows, so the page re-fetches the run. */
const MILESTONES = new Set([
  "run_started",
  "plan_created",
  "plan_revised",
  "awaiting_approval",
  "plan_approved",
  "plan_expired",
  "followup_requested",
  "followup_planned",
  "followup_approved",
  "followup_rejected",
  "followup_cancelled",
  "followup_expired",
  "draft_written",
  "run_finished",
  "run_paused",
]);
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
