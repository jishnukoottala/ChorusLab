import { TONE } from "@/lib/format";
import type { SubQuestion } from "@/lib/types";
import { Badge, buttonClass, fieldClass } from "./ui";

export const MAX_QUERIES = 2; // mirrors MAX_QUERIES_PER_QUESTION in backend agents/schemas.py

/** A question on the review card. `isNew` marks one the person added (the planner has not seen it yet). */
export interface DraftQuestion extends SubQuestion {
  isNew: boolean;
}

interface Props {
  question: DraftQuestion;
  number: number; // 1-based position: what labels and screen readers use
  updated: boolean; // the planner added or changed it in the last round
  locked: boolean;
  canRemove: boolean;
  onChange: (change: Partial<DraftQuestion>) => void;
  onRemove: () => void;
}

/** One sub-question: its wording, its searches (1 or 2), and a remove button. Read-only once the plan is locked. */
export function PlanQuestionEditor({ question, number, updated, locked, canRemove, onChange, onRemove }: Props) {
  const fieldId = `question-${question.id}`;
  const queries = question.search_queries;
  const setQuery = (index: number, value: string) => onChange({ search_queries: queries.map((q, i) => (i === index ? value : q)) });

  return (
    <li className="rounded-md border border-line p-3">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        {locked ? (
          <span className="text-sm font-medium">Question {number}</span>
        ) : (
          <label htmlFor={fieldId} className="text-sm font-medium">
            Question {number}
          </label>
        )}
        {updated && <Badge classes={TONE.info}>Updated by planner</Badge>}
        {question.isNew && <Badge classes={TONE.good}>Added by you</Badge>}
      </div>
      {locked ? (
        <p className="text-sm">{question.question}</p>
      ) : (
        <textarea
          id={fieldId}
          rows={2}
          maxLength={300}
          value={question.question}
          onChange={(e) => onChange({ question: e.target.value })}
          className={fieldClass}
        />
      )}
      {question.rationale && <p className="mt-1 text-xs text-fg-muted">Why: {question.rationale}</p>}

      <fieldset className="mt-2">
        <legend className="text-xs text-fg-muted">Web searches for question {number}</legend>
        {locked ? (
          <p className="text-xs text-fg-muted">{queries.join(" · ") || "The planner writes these."}</p>
        ) : (
          <div className="mt-1 space-y-2">
            {queries.map((query, index) => (
              <div key={index} className="flex gap-2">
                <label htmlFor={`${fieldId}-search-${index}`} className="sr-only">
                  Search {index + 1} for question {number}
                </label>
                <input
                  id={`${fieldId}-search-${index}`}
                  value={query}
                  maxLength={200}
                  onChange={(e) => setQuery(index, e.target.value)}
                  className={fieldClass}
                />
                <button
                  type="button"
                  onClick={() => onChange({ search_queries: queries.filter((_, i) => i !== index) })}
                  className={buttonClass("secondary")}
                  aria-label={`Remove search ${index + 1} from question ${number}`}
                >
                  Remove
                </button>
              </div>
            ))}
            {queries.length === 0 && <p className="text-xs text-fg-muted">The planner will write searches for this question.</p>}
            {queries.length < MAX_QUERIES && (
              <button type="button" onClick={() => onChange({ search_queries: [...queries, ""] })} className={buttonClass("secondary")}>
                Add a search to question {number}
              </button>
            )}
          </div>
        )}
      </fieldset>

      {!locked && canRemove && (
        <button type="button" onClick={onRemove} className={`${buttonClass("danger")} mt-3`}>
          Remove question {number}
        </button>
      )}
    </li>
  );
}
