"use client";

import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { formatRemaining } from "@/lib/format";
import type { PlanDecision, PlanReviewInfo, ResearchPlan, SubQuestion } from "@/lib/types";
import { PlanBudget } from "./plan-budget";
import { PlanOutlineEditor } from "./plan-outline-editor";
import { PlanQuestionEditor, type DraftQuestion } from "./plan-question-editor";
import { buttonClass, Card, ErrorMessage, eyebrowClass, fieldClass } from "./ui";

const MAX_QUESTIONS = 5; // the server's MAX_SUB_QUESTIONS default; the server enforces its own value
const MAX_NOTE = 500;
const TICK_MS = 30_000;

interface Props {
  runId: string;
  plan: ResearchPlan;
  review: PlanReviewInfo;
  onDecided: (action: PlanDecision["action"]) => void;
}

const toDraft = (plan: ResearchPlan): DraftQuestion[] => plan.sub_questions.map((q) => ({ ...q, isNew: false }));

/** What would be sent: trimmed text, empty searches and outline items left out. */
function clean(questions: DraftQuestion[], outline: string[]): ResearchPlan {
  return {
    sub_questions: questions.map(
      (q): SubQuestion => ({
        id: q.id,
        question: q.question.trim(),
        search_queries: q.search_queries.map((s) => s.trim()).filter(Boolean),
        rationale: q.rationale,
      }),
    ),
    report_outline: outline.map((o) => o.trim()).filter(Boolean),
  };
}

/** A fresh id for a question the person adds: "n1", "n2", ... (the server accepts short letter+digit ids). */
function nextId(questions: DraftQuestion[]): string {
  const used = new Set(questions.map((q) => q.id));
  let n = 1;
  while (used.has(`n${n}`)) n += 1;
  return `n${n}`;
}

/**
 * The plan review gate (FR-09, ADR-008). The person edits the plan and/or writes a note, and sends it back to the
 * planner (at most `max_rounds` times); or approves the plan exactly as shown; or rejects it. While there are unsent
 * changes, Approve is disabled: research only ever runs on a plan the person has seen.
 */
export function PlanReview({ runId, plan, review, onDecided }: Props) {
  const shown = useMemo(() => toDraft(plan), [plan]);
  const [questions, setQuestions] = useState<DraftQuestion[]>(shown);
  const [outline, setOutline] = useState<string[]>(plan.report_outline);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Count down on the server's clock: the browser's may be wrong.
  const [skew] = useState(() => Date.parse(review.server_time) - Date.now());
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(timer);
  }, []);

  // A revised plan arrives as a fresh card (keyed by round): move focus to its heading so it is not missed.
  useEffect(() => {
    if (review.round === 0) return;
    const heading = document.getElementById("plan-review-heading");
    heading?.setAttribute("tabindex", "-1");
    heading?.focus();
  }, [review.round]);

  const locked = review.round >= review.max_rounds;
  const draft = clean(questions, outline);
  const edited = JSON.stringify(draft) !== JSON.stringify(clean(shown, plan.report_outline));
  const dirty = edited || note.trim() !== "";
  const updated = new Set(review.updated);
  const remaining = Date.parse(review.expires_at) - (now + skew);

  async function send(decision: PlanDecision) {
    setBusy(true);
    setError(null);
    try {
      await api.decidePlan(runId, decision);
      onDecided(decision.action);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  function sendChanges() {
    const empty = draft.sub_questions.findIndex((q) => !q.question);
    if (empty >= 0) {
      setError(`Question ${empty + 1} is empty. Write it or remove it.`);
      return;
    }
    const decision: PlanDecision = { action: "revise" };
    if (edited) decision.edits = draft;
    if (note.trim()) decision.feedback = note.trim();
    void send(decision);
  }

  function discard() {
    setQuestions(shown);
    setOutline(plan.report_outline);
    setNote("");
    setError(null);
  }

  const change = (index: number, value: Partial<DraftQuestion>) =>
    setQuestions((qs) => qs.map((q, i) => (i === index ? { ...q, ...value } : q)));

  return (
    <Card title="Review the research plan" headingId="plan-review-heading">
      <p className={eyebrowClass}>
        Plan review {review.round} of {review.max_rounds} · Expires in {formatRemaining(remaining)}
      </p>
      <p className="mb-4 mt-2 text-sm text-fg-muted">
        {locked
          ? `You have used all ${review.max_rounds} planner rounds. Approve this plan or reject it.`
          : "Nothing is researched until you approve. Edit the questions, their searches or the outline, or write a note, and send it to the planner to rework the plan."}
      </p>

      <ul className="space-y-4">
        {questions.map((q, index) => (
          <PlanQuestionEditor
            key={q.id}
            question={q}
            number={index + 1}
            updated={updated.has(q.id) && !q.isNew}
            locked={locked}
            canRemove={questions.length > 1}
            onChange={(value) => change(index, value)}
            onRemove={() => setQuestions((qs) => qs.filter((_, i) => i !== index))}
          />
        ))}
      </ul>
      {!locked && (
        <div className="mt-3">
          <button
            type="button"
            disabled={questions.length >= MAX_QUESTIONS}
            aria-describedby="add-question-help"
            onClick={() => setQuestions((qs) => [...qs, { id: nextId(qs), question: "", search_queries: [], rationale: "", isNew: true }])}
            className={buttonClass("secondary")}
          >
            Add a question
          </button>
          <p id="add-question-help" className="mt-1 text-xs text-fg-muted">
            {questions.length >= MAX_QUESTIONS ? `A plan has at most ${MAX_QUESTIONS} questions. Remove one to add another.` : `Up to ${MAX_QUESTIONS} questions.`}
          </p>
        </div>
      )}

      <PlanOutlineEditor outline={outline} locked={locked} onChange={setOutline} />

      {!locked && (
        <div className="mt-4">
          <label htmlFor="planner-note" className="mb-1 block text-sm font-medium">
            Note to the planner (optional)
          </label>
          <textarea
            id="planner-note"
            rows={2}
            maxLength={MAX_NOTE}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            aria-describedby="planner-note-help"
            className={fieldClass}
          />
          <p id="planner-note-help" className="mt-1 text-xs text-fg-muted">
            For example: focus on Europe, skip pricing. {note.length} of {MAX_NOTE} characters.
          </p>
        </div>
      )}

      <PlanBudget estimate={review.estimate} questions={questions.length} shownQuestions={plan.sub_questions.length} />

      {error && (
        <div className="mt-3">
          <ErrorMessage>{error}</ErrorMessage>
        </div>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-3">
        {dirty && !locked && (
          <>
            <button type="button" disabled={busy} onClick={sendChanges} className={buttonClass()}>
              Send changes to planner
            </button>
            <button type="button" disabled={busy} onClick={discard} className={buttonClass("secondary")}>
              Discard changes
            </button>
          </>
        )}
        <button
          type="button"
          disabled={busy || dirty}
          onClick={() => void send({ action: "approve" })}
          aria-describedby={dirty ? "approve-help" : undefined}
          className={buttonClass(dirty ? "secondary" : "primary")}
        >
          Approve and start research
        </button>
        <button type="button" disabled={busy} onClick={() => void send({ action: "reject" })} className={buttonClass("danger")}>
          Reject and stop
        </button>
      </div>
      {dirty && (
        <p id="approve-help" className="mt-2 text-xs text-fg-muted">
          Send your changes to the planner, or discard them, before you approve.
        </p>
      )}
    </Card>
  );
}
