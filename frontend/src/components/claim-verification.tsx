import { TONE, VERDICT_META } from "@/lib/format";
import { FLAG_LABEL, SEVERITY_META, warningFlags } from "@/lib/report-check";
import type { RunResult } from "@/lib/types";
import { CitedSources } from "./cited-sources";
import { Badge, Card } from "./ui";

/** The headline reliability feature: every claim, its verdict, and the quote it rests on. */
export function ClaimVerification({ result }: { result: RunResult }) {
  const claims = result.draft?.sections.flatMap((s) => s.claims) ?? [];
  if (claims.length === 0) return null;
  const verdicts = new Map(result.verdicts.map((v) => [v.claim_id, v]));
  const sources = new Map(result.sources.map((s) => [s.id, s]));
  const supported = claims.filter((c) => verdicts.get(c.id)?.verdict === "supported").length;
  const isNew = new Set(result.new_claims ?? []); // new since the previous report version (ADR-009)
  const checks = new Map((result.assessment?.claims ?? []).map((c) => [c.claim_id, c])); // report check flags

  return (
    <Card title="Claim verification" headingId="claims-heading">
      <p className="mb-3 text-sm text-fg-muted">
        {supported} of {claims.length} claims were verified against their cited sources
        {result.revisions > 0 && ` after ${result.revisions} revision${result.revisions === 1 ? "" : "s"}`}.
      </p>
      <ul className="space-y-2">
        {claims.map((claim) => {
          const verdict = verdicts.get(claim.id);
          const meta = verdict ? VERDICT_META[verdict.verdict] : null;
          const check = checks.get(claim.id);
          const flags = check ? warningFlags(check.flags) : [];
          return (
            <li key={claim.id} id={`claim-${claim.id}`} className="scroll-mt-4">
              <details className="rounded-xl border border-line bg-canvas/40 p-3">
                <summary className="flex cursor-pointer flex-wrap items-center gap-2 text-sm">
                  {meta ? <Badge classes={meta.classes}>{meta.label}</Badge> : <Badge classes={TONE.neutral}>Not checked</Badge>}
                  {isNew.has(claim.id) && <Badge classes={TONE.info}>New in version {result.version}</Badge>}
                  {check?.severity === "weak" && <Badge classes={SEVERITY_META.weak.classes}>Weak</Badge>}
                  <span>{claim.text}</span>
                </summary>
                <div className="mt-3 space-y-2 text-sm">
                  <blockquote className="border-l-2 border-primary pl-3 text-fg-soft">{claim.quote}</blockquote>
                  <CitedSources ids={claim.citations} sources={sources} />
                  {verdict && <p className="text-fg-muted">Critic: {verdict.reason}</p>}
                  {flags.length > 0 && <p className="text-fg-muted">Report check: {flags.map((f) => FLAG_LABEL[f] ?? f).join("; ")}.</p>}
                </div>
              </details>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
