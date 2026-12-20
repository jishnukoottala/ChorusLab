/** API contracts. Mirrors backend/src/research_team/api/schemas.py and agents/schemas.py. */

export const TERMINAL_STATUSES = [
  "completed",
  "completed_with_warnings",
  "failed",
  "cancelled",
  "budget_exceeded",
  "expired",
] as const;

export type RunStatus =
  | (typeof TERMINAL_STATUSES)[number]
  | "pending"
  | "running"
  | "awaiting_approval"
  | "interrupted";

export type RunMode = "multi" | "single";

/** Mirrors GET /api/system/me (ADR-011). The server decides the role on every request and enforces it; the UI only
 * uses it to show or hide admin parts. */
export type Role = "admin" | "user";

/** A regular user's credits (ADR-011): 1 credit = 1 US cent. The admin is never charged, so gets none. */
export interface Credits {
  balance: number;
  reserved: number; // what runs in flight may still spend
  available: number; // balance minus reserved
  min_run: number; // the per-run credit cap range
  max_run: number;
  typical_run: [number, number]; // what a typical run uses, low and high
}

export interface Me {
  role: Role;
  login: string | null;
  user_id: string | null;
  credits: Credits | null;
}

/** Mirrors `ProviderName` in backend/src/research_team/config.py. */
export type ProviderName = "openai" | "anthropic" | "gemini";

/** The part of GET /api/system/status the UI needs: configured providers (failover order) and spend vs ceilings. */
export interface SpendWindow {
  committed_usd: number;
  ceiling_usd: number;
  remaining_usd: number;
}

export interface SystemStatus {
  providers: { provider: ProviderName; circuit: string }[];
  spend?: { daily: SpendWindow; monthly: SpendWindow }; // absent when the API predates T-19
}

export interface Limits {
  max_steps: number;
  max_tokens: number;
  max_cost_usd: number;
  max_revisions: number;
}

export interface Usage {
  steps: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
}

export interface SubQuestion {
  id: string;
  question: string;
  search_queries: string[];
  rationale: string;
}

export interface ResearchPlan {
  sub_questions: SubQuestion[];
  report_outline: string[];
}

export type Verdict = "supported" | "unsupported" | "insufficient_evidence";

export type VerdictCode = "no_citation" | "quote_not_found" | "not_supported" | "insufficient_evidence";

export interface ClaimVerdict {
  claim_id: string;
  verdict: Verdict;
  reason: string;
  code?: VerdictCode | null; // why it is not supported (ADR-009 part B); absent on runs from before
}

export interface Claim {
  id: string;
  text: string;
  citations: string[];
  quote: string;
  answers?: string[]; // question ids the writer tagged
}

/** The report check (ADR-009 part B, FR-18). Mirrors `agents/assessment.py`. */
export type QuestionStatus = "answered" | "partial" | "missing";
export type ClaimSeverity = "unsupported" | "weak" | "info" | "ok";
export type SourceRating = "high" | "medium" | "low" | "unknown";
export type AgeBucket = "last_year" | "one_to_three_years" | "older_than_three_years" | "undated";

export interface QuestionCheck {
  id: string;
  question: string;
  status: QuestionStatus;
  rule_status: QuestionStatus;
  judge_status: QuestionStatus | null;
  reason: string;
  claim_ids: string[];
}

export interface ClaimCheck {
  claim_id: string;
  answers: string[];
  flags: string[];
  severity: ClaimSeverity;
}

export interface SectionCheck {
  heading: string;
  claims: number;
  relevance: "core" | "useful" | "off_target" | null;
  reason: string;
  moved_to_appendix: boolean;
}

export interface SourceCheck {
  id: string;
  domain: string;
  type: string;
  type_label: string;
  rating: SourceRating;
  published: string | null;
  age: AgeBucket;
}

export interface Assessment {
  questions: QuestionCheck[];
  coverage: { answered: number; partial: number; missing: number; total: number };
  claims: ClaimCheck[];
  sections: SectionCheck[];
  sources: SourceCheck[];
  mix: { by_rating: Record<SourceRating, number>; by_age: Record<AgeBucket, number> };
  judge: { ran: boolean; route: string[]; calibrated: boolean; skipped_reason: string | null; note: string | null };
}

export interface DraftReport {
  title: string;
  sections: { heading: string; claims: Claim[] }[];
  limitations: string;
}

export interface SourceInfo {
  id: string;
  url: string;
  title: string;
  citation: number | null;
  injection_flags: string[];
}

export interface RunResult {
  sources: SourceInfo[];
  verdicts: ClaimVerdict[];
  revisions: number;
  draft: DraftReport | null;
  version?: number; // which report version this is (ADR-009); absent on reports from before versions were kept
  new_claims?: string[]; // claim ids new since the previous version
  assessment?: Assessment | null; // multi-agent reports from part B on (ADR-009)
}

/** What the report is for (ADR-009 part C); fixed once the run starts. */
export type Intent = "general" | "presentation" | "data_analysis" | "learning" | "decision_brief";

/**
 * A run as the API returns it. The admin gets mode, provider, limits and usage in USD; a regular user gets none of
 * them and `credits_used` instead (ADR-011, `api/user_views.py`), so those fields are optional here.
 */
export interface Run {
  id: string;
  topic: string;
  mode?: RunMode; // admin only
  llm_provider?: ProviderName | null; // admin only
  allow_domains: string[]; // empty = any site
  block_domains: string[];
  status: RunStatus;
  require_plan_approval?: boolean; // admin only
  limits?: Limits; // admin only
  plan: ResearchPlan | null;
  error: string | null; // a user gets plain words, the admin the raw error
  usage?: Usage; // admin only
  credits_used?: number; // users only: 1 credit = 1 US cent
  credit_cap?: number; // users only: the most this run may spend, in credits
  has_report: boolean;
  intent: Intent;
  audience: string | null;
  writer_note: string | null;
  created_at: string;
  updated_at: string;
  finished_at: string | null;
}

/** What the plan review card shows (ADR-008). Present only while the run awaits approval. The admin gets USD, a
 * user the same amounts in credits (ADR-011). */
export interface AdminEstimate {
  typical_usd: number;
  high_usd: number;
  per_question_usd: number;
  spent_usd: number;
  cap_usd: number;
}

export interface UserEstimate {
  typical_credits: number;
  high_credits: number;
  per_question_credits: number;
  spent_credits: number;
  cap_credits: number;
}

export type PlanEstimate = AdminEstimate | UserEstimate;

export interface PlanReviewInfo {
  round: number;
  max_rounds: number;
  awaiting_since: string;
  expires_at: string;
  server_time: string; // the countdown uses the server's clock, not the browser's
  updated: string[]; // question ids the planner added or changed in the last round
  estimate: PlanEstimate;
}

/** Mirrors `PlanDecisionIn`: approve carries no plan (research runs on the plan that was shown). */
export type PlanDecision =
  | { action: "approve" }
  | { action: "reject" }
  | { action: "revise"; edits?: ResearchPlan; feedback?: string };

/** The gap plan a follow-up request produced (ADR-009): only new research, shown before any search. */
export interface GapPlan {
  sub_questions: SubQuestion[];
  sections_to_change: string[];
  new_sections: string[];
}

export interface FollowupInfo {
  round: number; // approved rounds so far
  max_rounds: number;
  can_request: boolean;
  cap_usd?: number; // each round's own limit (admin)
  cap_credits?: number; // the same in credits (users)
  pending_plan: GapPlan | null;
  estimate: PlanEstimate | null;
  awaiting_since: string | null;
  expires_at: string | null;
  server_time: string | null;
}

/** Mirrors `FollowupIn`: four optional parts, at least one given. */
export interface FollowupRequest {
  missing_questions: string[];
  missing_sections: string[];
  angle?: string;
  note?: string;
}

export interface ReportVersion {
  version: number;
  trigger: "initial" | "followup";
  created_at: string;
  cost_usd?: number; // admin only
}

export interface RunDetail extends Run {
  report_markdown: string | null;
  result: RunResult | null;
  review: PlanReviewInfo | null;
  followup: FollowupInfo | null; // multi-agent runs only
  versions: ReportVersion[];
}

export interface RunList {
  items: Run[];
  total: number;
  limit: number;
  offset: number;
}

/** Mode, provider, plan approval and limits are the admin's: a user who sends any of them gets 403 (ADR-011). */
export interface CreateRunInput {
  topic: string;
  mode?: RunMode; // admin only
  llm_provider?: ProviderName; // admin only; omitted = automatic failover chain
  require_plan_approval?: boolean; // admin only; omitted = review the plan (the API default)
  limits?: Partial<Limits>; // admin only
  credit_cap?: number; // users only: the most this run may spend, in credits (omitted = the most allowed)
  allow_domains?: string[];
  block_domains?: string[];
  intent?: Intent; // omitted = general
  audience?: string;
  writer_note?: string; // the person's wishes for sections, order or content
}

export interface TraceEvent {
  seq: number;
  run_id: string;
  type: string;
  agent: string;
  payload: Record<string, unknown>;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  ts: string;
}
