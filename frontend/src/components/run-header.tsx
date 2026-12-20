import Link from "next/link";
import { formatCredits, formatDateTime, isTerminal } from "@/lib/format";
import { intentLabel } from "@/lib/intents";
import { providerLabel } from "@/lib/providers";
import type { Run } from "@/lib/types";
import { StatusBadge } from "./status-badge";
import { buttonClass } from "./ui";

interface Props {
  run: Run;
  onCancel: () => void;
  onResume: () => void;
}

export function RunHeader({ run, onCancel, onResume }: Props) {
  const canCancel = !isTerminal(run.status);
  // A user's runs are always multi-agent, so the API leaves the mode out for them (ADR-011).
  const canResume = (run.mode ?? "multi") === "multi" && (run.status === "interrupted" || run.status === "failed");
  return (
    <div className="mb-6">
      <Link href="/" className="text-sm text-fg-soft underline underline-offset-4 hover:text-fg">
        ← All runs
      </Link>
      <div className="mt-2 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="font-display text-2xl font-medium tracking-tight sm:text-3xl">{run.topic}</h1>
          <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-fg-muted">
            <StatusBadge status={run.status} />
            {run.mode && <span>{run.mode === "multi" ? "Multi-agent" : "Single-agent baseline"}</span>}
            <span>Purpose: {intentLabel(run.intent)}</span>
            {run.audience && <span>For: {run.audience}</span>}
            {run.writer_note && <span className="max-w-prose">Note to the writer: {run.writer_note}</span>}
            {run.mode && <span>Provider: {run.llm_provider ? `${providerLabel(run.llm_provider)} only` : "Automatic"}</span>}
            {run.credits_used !== undefined && isTerminal(run.status) && <span>Used {formatCredits(run.credits_used)}</span>}
            {run.credit_cap !== undefined && !isTerminal(run.status) && <span>Up to {formatCredits(run.credit_cap)}</span>}
            {run.allow_domains.length > 0 && <span>Only: {run.allow_domains.join(", ")}</span>}
            {run.block_domains.length > 0 && <span>Never: {run.block_domains.join(", ")}</span>}
            <span>Started {formatDateTime(run.created_at)}</span>
            <span className="font-mono text-xs">{run.id}</span>
          </p>
        </div>
        <div className="flex gap-2">
          {canResume && (
            <button type="button" onClick={onResume} className={buttonClass()}>
              Resume run
            </button>
          )}
          {canCancel && (
            <button type="button" onClick={onCancel} className={buttonClass("danger")}>
              Cancel run
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
