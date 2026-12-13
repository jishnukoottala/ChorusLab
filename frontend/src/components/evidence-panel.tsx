import { coverageText, FLAG_LABEL, SEVERITY_META, warningFlags } from "@/lib/report-check";
import type { RunResult } from "@/lib/types";
import { QuestionStatusList } from "./question-status";
import { SourceMix } from "./source-mix";
import { Badge, Card, eyebrowClass } from "./ui";

/**
 * The report check (ADR-009 part B, FR-18 B-7): is this report valid? Question status first, then flagged claims by
 * severity, then the source mix. No score: model judgments are labelled "checked by AI" until calibrated (B-8, T-87).
 */
export function EvidencePanel({ result }: { result: RunResult }) {
  const check = result.assessment;
  if (!check) return null;
  const claims = new Map((result.draft?.sections.flatMap((s) => s.claims) ?? []).map((c) => [c.id, c]));
  const flagged = (["unsupported", "weak"] as const).map((severity) => ({
    severity,
    items: check.claims.filter((c) => c.severity === severity),
  }));
  const moved = check.sections.filter((s) => s.moved_to_appendix);

  return (
    <Card title="Report check" headingId="report-check-heading">
      <p className="text-base font-medium">{coverageText(check.coverage)}.</p>
      <p className="mb-3 text-xs text-fg-muted">
        {check.judge.ran
          ? "Statuses combine a code check with a check by AI, which can only lower a status. The AI check is not yet calibrated against human labels."
          : `Statuses come from the code check only: ${check.judge.skipped_reason ?? "the AI check did not run"}.`}
      </p>
      <QuestionStatusList questions={check.questions} />

      <div className="mt-4">
        <p className={eyebrowClass}>Flagged claims</p>
        {flagged.every((g) => g.items.length === 0) ? (
          <p className="mt-1 text-sm">No claim is flagged.</p>
        ) : (
          flagged
            .filter((g) => g.items.length > 0)
            .map((group) => (
              <div key={group.severity} className="mt-2">
                <Badge classes={SEVERITY_META[group.severity].classes}>
                  {SEVERITY_META[group.severity].label}: {group.items.length}
                </Badge>
                <ul className="mt-1 space-y-1 text-sm">
                  {group.items.map((c) => (
                    <li key={c.claim_id}>
                      <a href={`#claim-${c.claim_id}`} className="text-primary underline">
                        {claims.get(c.claim_id)?.text ?? c.claim_id}
                      </a>
                      <span className="text-fg-muted">: {warningFlags(c.flags).map((f) => FLAG_LABEL[f] ?? f).join("; ")}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ))
        )}
      </div>

      {moved.length > 0 && (
        <p className="mt-4 text-sm">
          Moved to the appendix as off-target (checked by AI): {moved.map((s) => s.heading).join(", ")}. Nothing was deleted.
        </p>
      )}
      {check.judge.note && <p className="mt-2 text-sm text-fg-muted">{check.judge.note}</p>}
      <div className="mt-4">
        <SourceMix assessment={check} sources={result.sources} />
      </div>
    </Card>
  );
}
