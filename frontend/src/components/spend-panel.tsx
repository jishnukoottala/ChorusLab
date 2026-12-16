"use client";

import { api } from "@/lib/api";
import { formatCost } from "@/lib/format";
import { usePolling } from "@/lib/use-polling";
import { Card, Meter } from "./ui";

const REFRESH_MS = 60_000; // context only; a run's own page shows its live spend

/** Spend so far against the aggregate ceilings that cap what all runs together may cost (T-19). */
export function SpendPanel() {
  const { data } = usePolling(api.systemStatus, REFRESH_MS);
  // Quiet failure: spend is context, and the dashboard must stay usable if the status call fails, or if the API
  // is older than this UI and does not report spend at all (the two are deployed separately).
  if (!data?.spend) return null;
  const { daily, monthly } = data.spend;
  const shown = (w: { committed_usd: number; ceiling_usd: number }) => `${formatCost(w.committed_usd)} of ${formatCost(w.ceiling_usd)}`;
  return (
    <Card title="Spend ceilings" headingId="spend-heading">
      <div className="space-y-3">
        <Meter label="Last 24 hours" value={daily.committed_usd} max={daily.ceiling_usd} shown={shown(daily)} />
        <Meter label="Last 30 days" value={monthly.committed_usd} max={monthly.ceiling_usd} shown={shown(monthly)} />
      </div>
      <p className="mt-3 text-xs text-fg-muted">
        Finished runs count at their real cost. A running run counts at its cost cap until it ends. New runs are refused
        if they could push either total over its ceiling.
      </p>
    </Card>
  );
}
