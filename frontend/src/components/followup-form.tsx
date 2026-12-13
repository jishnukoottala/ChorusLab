"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { formatCost } from "@/lib/format";
import type { FollowupInfo, FollowupRequest } from "@/lib/types";
import { buttonClass, Card, ErrorMessage, eyebrowClass, fieldClass } from "./ui";

// The server's limits (ADR-009); it enforces its own and says so if a part is too long.
const MAX_ITEMS = 3;
const MAX_TEXT = 300;
const MAX_HEADING = 120;
const MAX_NOTE = 500;

function ItemList({
  label,
  name,
  items,
  maxLength,
  addLabel,
  onChange,
}: {
  label: string;
  name: string;
  items: string[];
  maxLength: number;
  addLabel: string;
  onChange: (items: string[]) => void;
}) {
  return (
    <fieldset className="mt-4">
      <legend className="mb-1 text-sm font-medium">{label}</legend>
      <ul className="space-y-2">
        {items.map((item, index) => (
          <li key={index} className="flex gap-2">
            <label htmlFor={`${name}-${index}`} className="sr-only">
              {`${label} ${index + 1}`}
            </label>
            <input
              id={`${name}-${index}`}
              value={item}
              maxLength={maxLength}
              onChange={(e) => onChange(items.map((v, i) => (i === index ? e.target.value : v)))}
              className={fieldClass}
            />
            <button
              type="button"
              onClick={() => onChange(items.filter((_, i) => i !== index))}
              aria-label={`Remove ${label.toLowerCase()} ${index + 1}`}
              className={buttonClass("secondary")}
            >
              Remove
            </button>
          </li>
        ))}
      </ul>
      {items.length < MAX_ITEMS && (
        <button type="button" onClick={() => onChange([...items, ""])} className={`${buttonClass("secondary")} mt-2`}>
          {addLabel}
        </button>
      )}
    </fieldset>
  );
}

/**
 * "Not what I needed" (FR-20, ADR-009). The person says what is missing; a planner turns it into new research, which
 * they see with its estimate before anything is searched. A finished report is never lost: every version is kept.
 */
export function FollowupForm({ runId, followup, onSent }: { runId: string; followup: FollowupInfo; onSent: () => void }) {
  const [open, setOpen] = useState(false);
  const [questions, setQuestions] = useState<string[]>([""]);
  const [sections, setSections] = useState<string[]>([]);
  const [angle, setAngle] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const next = followup.round + 1;
  if (!open) {
    return (
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" onClick={() => setOpen(true)} className={buttonClass("secondary")} aria-describedby="followup-help">
          Not what I needed
        </button>
        <p id="followup-help" className="text-xs text-fg-muted">
          Ask for what is missing. Follow-up {next} of {followup.max_rounds}, with its own limit of {formatCost(followup.cap_usd)}.
        </p>
      </div>
    );
  }

  const body: FollowupRequest = {
    missing_questions: questions.map((q) => q.trim()).filter(Boolean),
    missing_sections: sections.map((s) => s.trim()).filter(Boolean),
    ...(angle.trim() ? { angle: angle.trim() } : {}),
    ...(note.trim() ? { note: note.trim() } : {}),
  };
  const empty = !body.missing_questions.length && !body.missing_sections.length && !body.angle && !body.note;

  async function send() {
    if (empty) {
      setError("Say what is missing: a question, a section, an angle or a note.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.requestFollowup(runId, body);
      onSent();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <Card title="What is missing?" headingId="followup-form-heading">
      <p className={eyebrowClass}>
        Follow-up {next} of {followup.max_rounds} · Own limit {formatCost(followup.cap_usd)}
      </p>
      <p className="mt-2 text-sm text-fg-muted">
        Fill in any part. A planner turns it into new research only, and you approve that plan and its estimate before anything is
        searched. The current report stays available as an earlier version.
      </p>
      <ItemList
        label="Missing question"
        name="followup-question"
        items={questions}
        maxLength={MAX_TEXT}
        addLabel="Add a question"
        onChange={setQuestions}
      />
      <ItemList
        label="Section you want"
        name="followup-section"
        items={sections}
        maxLength={MAX_HEADING}
        addLabel="Add a section"
        onChange={setSections}
      />
      <div className="mt-4">
        <label htmlFor="followup-angle" className="mb-1 block text-sm font-medium">
          A different angle (optional)
        </label>
        <input id="followup-angle" value={angle} maxLength={MAX_TEXT} onChange={(e) => setAngle(e.target.value)} className={fieldClass} />
      </div>
      <div className="mt-4">
        <label htmlFor="followup-note" className="mb-1 block text-sm font-medium">
          Note (optional)
        </label>
        <textarea
          id="followup-note"
          rows={2}
          maxLength={MAX_NOTE}
          value={note}
          onChange={(e) => setNote(e.target.value)}
          aria-describedby="followup-note-help"
          className={fieldClass}
        />
        <p id="followup-note-help" className="mt-1 text-xs text-fg-muted">
          {note.length} of {MAX_NOTE} characters.
        </p>
      </div>
      {error && (
        <div className="mt-3">
          <ErrorMessage>{error}</ErrorMessage>
        </div>
      )}
      <div className="mt-4 flex flex-wrap gap-3">
        <button type="button" disabled={busy} onClick={() => void send()} className={buttonClass()}>
          Plan the follow-up
        </button>
        <button type="button" disabled={busy} onClick={() => setOpen(false)} className={buttonClass("secondary")}>
          Cancel
        </button>
      </div>
    </Card>
  );
}
