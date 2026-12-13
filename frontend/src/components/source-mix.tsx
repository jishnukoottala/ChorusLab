import { AGE_LABEL, mixText, RATING_LABEL } from "@/lib/report-check";
import type { Assessment, SourceInfo } from "@/lib/types";
import { eyebrowClass } from "./ui";

/** B-6: the type, rating and date of every cited source, with the summary sentence first. */
export function SourceMix({ assessment, sources }: { assessment: Assessment; sources: SourceInfo[] }) {
  const byId = new Map(sources.map((s) => [s.id, s]));
  return (
    <div>
      <p className={eyebrowClass}>Sources</p>
      <p className="mt-1 text-sm">{mixText(assessment.mix)}</p>
      <details className="mt-2 text-sm">
        <summary className="cursor-pointer text-fg-muted">Each source&apos;s type, rating and date</summary>
        <ul className="mt-2 space-y-1">
          {assessment.sources.map((s) => {
            const citation = byId.get(s.id)?.citation;
            return (
              <li key={s.id} className="break-words">
                {citation ? (
                  <a href={`#source-${citation}`} className="text-primary underline">
                    [{citation}] {s.domain}
                  </a>
                ) : (
                  <span>{s.domain}</span>
                )}
                <span className="text-fg-muted">
                  : {s.type_label}, rated {RATING_LABEL[s.rating]}, {s.published ? `dated ${s.published}` : "date unknown"}
                  {s.age === "older_than_three_years" && ` (${AGE_LABEL[s.age]})`}
                </span>
              </li>
            );
          })}
        </ul>
      </details>
    </div>
  );
}
