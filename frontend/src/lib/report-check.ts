/** Words and tones for the report check (ADR-009 part B). The same sentences as the Markdown "Report check" section. */
import { TONE } from "./format";
import type { AgeBucket, Assessment, ClaimSeverity, QuestionStatus, SourceRating } from "./types";

export const QUESTION_STATUS_META: Record<QuestionStatus, { label: string; classes: string }> = {
  answered: { label: "Answered", classes: TONE.good },
  partial: { label: "Partly answered", classes: TONE.warn },
  missing: { label: "Not answered", classes: TONE.bad },
};

export const SEVERITY_META: Record<Exclude<ClaimSeverity, "ok" | "info">, { label: string; classes: string }> = {
  unsupported: { label: "Unsupported", classes: TONE.bad },
  weak: { label: "Weak", classes: TONE.caution },
};

/** One plain sentence per flag. `undated_source` is informational only and never shown as a warning. */
export const FLAG_LABEL: Record<string, string> = {
  no_citation: "cites no source found in this run",
  quote_not_found: "its quote is not in the cited page",
  not_supported: "the cited page does not support it",
  insufficient_evidence: "the evidence is not enough",
  single_low_quality_source: "rests on one low-rated source",
  old_source: "every cited source is older than 3 years",
};

export const RATING_LABEL: Record<SourceRating, string> = { high: "high", medium: "medium", low: "low", unknown: "unrated" };
export const AGE_LABEL: Record<AgeBucket, string> = {
  last_year: "from the last year",
  one_to_three_years: "from one to three years ago",
  older_than_three_years: "older than 3 years",
  undated: "undated",
};

/** "3 of 5 questions answered, 1 partial, 1 missing". Partial is not counted as answered. */
export function coverageText(coverage: Assessment["coverage"]): string {
  const head = `${coverage.answered} of ${coverage.total} question${coverage.total === 1 ? "" : "s"} answered`;
  const extra = [
    coverage.partial ? `${coverage.partial} partial` : "",
    coverage.missing ? `${coverage.missing} missing` : "",
  ].filter(Boolean);
  return [head, ...extra].join(", ");
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

export function mixText(mix: Assessment["mix"]): string {
  const ratings = (Object.keys(RATING_LABEL) as SourceRating[]).filter((k) => mix.by_rating[k]);
  const total = ratings.reduce((sum, k) => sum + mix.by_rating[k], 0);
  if (total === 0) return "No sources were cited.";
  const ages = (Object.keys(AGE_LABEL) as AgeBucket[]).filter((k) => mix.by_age[k]);
  return (
    `${plural(total, "source")}: ${ratings.map((k) => `${mix.by_rating[k]} ${RATING_LABEL[k]}`).join(", ")}. ` +
    `${ages.map((k) => `${mix.by_age[k]} ${AGE_LABEL[k]}`).join(", ")}.`
  );
}

/** Flags worth a warning on a claim: everything except the informational "undated". */
export const warningFlags = (flags: string[]): string[] => flags.filter((f) => f !== "undated_source");
