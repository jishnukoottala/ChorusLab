import type { CreateRunInput, FollowupRequest, Me, PlanDecision, Run, RunDetail, RunList, SystemStatus } from "./types";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

const BASE = "/api/backend";
export const SESSION_EXPIRED_EVENT = "session-expired";

/** FastAPI returns `detail` as a string, or as a list of validation problems. */
function describeError(detail: unknown, fallback: string): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    // pydantic prefixes errors raised by our own validators with "Value error, "; that is noise to a person.
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => `${d.loc?.slice(1).join(".") ?? "input"}: ${d.msg?.replace(/^Value error, /, "")}`)
      .join("; ");
  }
  return fallback;
}

/** Gateway errors mean the API did not answer in time; on Render's free plan that is usually a cold start. */
function fallbackMessage(status: number): string {
  if (status === 502 || status === 503 || status === 504) {
    return `The research backend is unavailable (${status}). It may be starting up; try again in a minute.`;
  }
  return `Request failed (${status})`;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    ...init,
    headers: { "content-type": "application/json", ...init.headers },
    cache: "no-store",
  });
  // Announce expiry once, centrally; <SessionWatcher> performs the navigation.
  if (response.status === 401 && typeof window !== "undefined") window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT));
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: unknown };
    throw new ApiError(response.status, describeError(body.detail, fallbackMessage(response.status)));
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export const api = {
  listRuns: () => request<RunList>("/runs?limit=50"),
  me: () => request<Me>("/system/me"),
  /** Admin only (ADR-011): a regular user gets 403. */
  systemStatus: () => request<SystemStatus>("/system/status"),
  getRun: (id: string) => request<RunDetail>(`/runs/${id}`),
  createRun: (input: CreateRunInput) => post<Run>("/runs", input),
  decidePlan: (id: string, decision: PlanDecision) => post<void>(`/runs/${id}/approve`, decision),
  cancelRun: (id: string) => post<void>(`/runs/${id}/cancel`),
  resumeRun: (id: string) => post<void>(`/runs/${id}/resume`),
  reportUrl: (id: string) => `${BASE}/runs/${id}/report.md`,
  /** Built on the server from the latest report (ADR-009 part C). */
  exportUrl: (id: string, file: "report.pdf" | "report.xlsx" | "claims.csv") => `${BASE}/runs/${id}/${file}`,
  requestFollowup: (id: string, body: FollowupRequest) => post<void>(`/runs/${id}/followup`, body),
  /** A gap plan takes approve or reject only (ADR-009). */
  decideFollowup: (id: string, action: "approve" | "reject") => post<void>(`/runs/${id}/approve`, { action }),
  versionUrl: (id: string, version: number) => `${BASE}/runs/${id}/versions/${version}/report.md`,
  getVersionMarkdown: async (id: string, version: number): Promise<string> => {
    const response = await fetch(api.versionUrl(id, version), { cache: "no-store" });
    if (!response.ok) throw new ApiError(response.status, `Could not load version ${version} (${response.status})`);
    return response.text();
  },
};

export async function login(token: string): Promise<void> {
  const response = await fetch("/api/session", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ token }),
  });
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string };
    throw new ApiError(response.status, body.detail ?? "Sign-in failed.");
  }
}

export async function logout(): Promise<void> {
  await fetch("/api/session", { method: "DELETE" });
}
