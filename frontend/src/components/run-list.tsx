"use client";

import Link from "next/link";
import { api } from "@/lib/api";
import { formatCost, formatCredits, formatDateTime } from "@/lib/format";
import type { Run } from "@/lib/types";
import type { RunList as RunListData, RunStatus } from "@/lib/types";
import { usePolling } from "@/lib/use-polling";
import { StatusBadge } from "./status-badge";
import { Card, ErrorMessage, buttonClass } from "./ui";

/** Refresh quickly only while a listed run is still moving; otherwise the list rarely changes on its own. */
const ACTIVE_REFRESH_MS = 5_000;
const IDLE_REFRESH_MS = 60_000;
const MOVING_STATUSES: ReadonlySet<RunStatus> = new Set(["pending", "running"]);

/** Poll interval for the list: fast while any listed run is still moving. */
export function listInterval(list: RunListData | null): number {
  return list?.items.some((run) => MOVING_STATUSES.has(run.status)) ? ACTIVE_REFRESH_MS : IDLE_REFRESH_MS;
}

/** What a run has used: USD for the admin, credits for a user. */
const spentOf = (run: Run): string =>
  run.usage ? formatCost(run.usage.cost_usd) : formatCredits(Math.round(run.credits_used ?? 0));

export function RunList() {
  const { data, error, stopped, refresh } = usePolling(api.listRuns, listInterval);
  // The admin's list carries mode and USD, a user's credits only (ADR-011): go by what the server sent.
  const admin = data?.items.some((run) => run.usage !== undefined) ?? false;

  return (
    <Card title="Recent runs" headingId="runs-heading">
      {error && <ErrorMessage>Could not load runs: {error.message}</ErrorMessage>}
      {error && stopped && (
        <button type="button" onClick={() => void refresh()} className={`${buttonClass("secondary")} mt-2`}>
          Try again
        </button>
      )}
      {!data && !error && <p className="text-sm text-fg-muted">Loading…</p>}
      {data && data.items.length === 0 && <p className="text-sm text-fg-muted">No runs yet. Start one on the left.</p>}
      {data && data.items.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Most recent research runs, newest first</caption>
            <thead>
              <tr className="border-b border-line text-fg-muted">
                <th scope="col" className="py-2 pr-3 font-mono text-xs font-normal uppercase tracking-wide">Topic</th>
                <th scope="col" className="py-2 pr-3 font-mono text-xs font-normal uppercase tracking-wide">Status</th>
                {admin && <th scope="col" className="py-2 pr-3 font-mono text-xs font-normal uppercase tracking-wide">Mode</th>}
                <th scope="col" className="py-2 pr-3 text-right font-mono text-xs font-normal uppercase tracking-wide">
                  {admin ? "Cost" : "Credits"}
                </th>
                <th scope="col" className="py-2 font-mono text-xs font-normal uppercase tracking-wide">Started</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((run) => (
                <tr key={run.id} className="border-b border-line-subtle last:border-0">
                  <td className="max-w-xs py-2 pr-3">
                    <Link href={`/runs/${run.id}`} className="font-medium text-primary underline">
                      {run.topic}
                    </Link>
                  </td>
                  <td className="py-2 pr-3"><StatusBadge status={run.status} /></td>
                  {admin && <td className="py-2 pr-3">{run.mode === "multi" ? "Multi" : "Single"}</td>}
                  <td className="py-2 pr-3 text-right tabular-nums">{spentOf(run)}</td>
                  <td className="whitespace-nowrap py-2">{formatDateTime(run.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
