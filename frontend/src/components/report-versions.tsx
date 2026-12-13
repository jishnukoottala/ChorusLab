"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { Intent, ReportVersion } from "@/lib/types";
import { ReportView } from "./report-view";
import { ErrorMessage, fieldClass, Notice } from "./ui";

/**
 * The report with its versions (ADR-009, A-9): the latest is shown; earlier ones stay readable and downloadable.
 * With one version this is just the report.
 */
export function ReportVersions({
  runId,
  markdown,
  versions,
  newClaims,
  intent,
}: {
  runId: string;
  markdown: string;
  versions: ReportVersion[];
  newClaims: number;
  intent?: Intent;
}) {
  const latest = versions.at(-1)?.version ?? 1;
  const [chosen, setChosen] = useState<number | null>(null); // null = the latest
  const [loaded, setLoaded] = useState<Record<number, string>>({});
  const [error, setError] = useState<string | null>(null);
  // A new version arrived (a follow-up finished): show it (state adjusted while rendering, not in an effect).
  const [seenLatest, setSeenLatest] = useState(latest);
  if (seenLatest !== latest) {
    setSeenLatest(latest);
    setChosen(null);
  }
  const selected = chosen ?? latest;

  function choose(version: number) {
    setError(null);
    setChosen(version === latest ? null : version);
    if (version === latest || loaded[version] !== undefined) return;
    api
      .getVersionMarkdown(runId, version)
      .then((text) => setLoaded((all) => ({ ...all, [version]: text })))
      .catch((e: Error) => setError(e.message));
  }

  if (versions.length < 2) return <ReportView runId={runId} markdown={markdown} intent={intent} />;

  const showingEarlier = selected !== latest;
  const shown = showingEarlier ? (loaded[selected] ?? null) : markdown;
  const toolbar = (
    <div className="mb-4 space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <label htmlFor="report-version" className="text-sm font-medium">
          Version
        </label>
        <select
          id="report-version"
          value={selected}
          onChange={(e) => choose(Number(e.target.value))}
          className={`${fieldClass} w-auto`}
        >
          {versions.map((v) => (
            <option key={v.version} value={v.version}>
              {`Version ${v.version} of ${latest}${v.trigger === "followup" ? " (follow-up)" : ""}${v.version === latest ? ", latest" : ""}`}
            </option>
          ))}
        </select>
      </div>
      {showingEarlier ? (
        <Notice>You are reading an earlier version. The latest is version {latest}.</Notice>
      ) : (
        newClaims > 0 && (
          <p className="text-sm text-fg-muted">
            Version {latest} adds {newClaims} new claim{newClaims === 1 ? "" : "s"}, marked New under Claim verification.
          </p>
        )
      )}
      {error && <ErrorMessage>{error}</ErrorMessage>}
    </div>
  );
  if (shown === null) {
    return <ReportView runId={runId} markdown="Loading this version…" version={selected} toolbar={toolbar} />;
  }
  return (
    <ReportView runId={runId} markdown={shown} version={showingEarlier ? selected : undefined} toolbar={toolbar} intent={intent} />
  );
}
