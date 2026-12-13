import { QUESTION_STATUS_META } from "@/lib/report-check";
import type { QuestionCheck } from "@/lib/types";
import { Badge } from "./ui";

/** B-2: each research question with its status and one line of reason, worst first. */
const ORDER = { missing: 0, partial: 1, answered: 2 } as const;

export function QuestionStatusList({ questions }: { questions: QuestionCheck[] }) {
  const sorted = [...questions].sort((a, b) => ORDER[a.status] - ORDER[b.status]);
  return (
    <ul className="space-y-2" aria-label="Research questions and their status">
      {sorted.map((q) => {
        const meta = QUESTION_STATUS_META[q.status];
        return (
          <li key={q.id} className="rounded-xl border border-line bg-canvas/40 p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <Badge classes={meta.classes}>{meta.label}</Badge>
              <span className="font-medium">{q.question}</span>
            </div>
            <p className="mt-1 text-fg-muted">
              {q.reason}
              {q.claim_ids.length > 0 && (
                <>
                  {" "}
                  Claims:{" "}
                  {q.claim_ids.map((cid, i) => (
                    <span key={cid}>
                      {i > 0 && ", "}
                      <a href={`#claim-${cid}`} className="text-primary underline">
                        {cid}
                      </a>
                    </span>
                  ))}
                </>
              )}
            </p>
          </li>
        );
      })}
    </ul>
  );
}
