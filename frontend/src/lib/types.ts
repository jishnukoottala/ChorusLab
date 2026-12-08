/** API contracts. Mirrors backend/src/research_team/api/schemas.py and agents/schemas.py. */

export const TERMINAL_STATUSES = [
  "completed",
  "completed_with_warnings",
  "failed",
  "cancelled",
  "budget_exceeded",
] as const;

export type RunStatus =
  | (typeof TERMINAL_STATUSES)[number]
  | "pending"
  | "running"
  | "awaiting_approval"
  | "interrupted";

export type RunMode = "multi" | "single";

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

export interface ClaimVerdict {
  claim_id: string;
  verdict: Verdict;
  reason: string;
}

export interface Claim {
  id: string;
  text: string;
  citations: string[];
  quote: string;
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
}

export interface Run {
  id: string;
  topic: string;
  mode: RunMode;
  llm_provider: ProviderName | null;
  allow_domains: string[]; // empty = any site
  block_domains: string[];
  status: RunStatus;
  require_plan_approval: boolean;
  limits: Limits;
  plan: ResearchPlan | null;
  error: string | null;
  usage: Usage;
  has_report: boolean;
  created_at: string;
  updated_at: string;
  finished_at: string | null;
}

export interface RunDetail extends Run {
  report_markdown: string | null;
  result: RunResult | null;
}

export interface RunList {
  items: Run[];
  total: number;
  limit: number;
  offset: number;
}

export interface CreateRunInput {
  topic: string;
  mode: RunMode;
  llm_provider?: ProviderName; // omitted = automatic failover chain
  require_plan_approval: boolean;
  limits?: Partial<Limits>;
  allow_domains?: string[];
  block_domains?: string[];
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
