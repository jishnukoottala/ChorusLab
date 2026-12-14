import type { Intent } from "./types";

/** What a report is for (ADR-009 part C). Mirrors `PROFILES` in backend/src/research_team/agents/intent.py. */
export const INTENTS: { value: Intent; label: string; help: string }[] = [
  { value: "general", label: "General report", help: "A balanced report: context, key facts and recent developments." },
  { value: "presentation", label: "Presentation", help: "Short, quotable findings, with key messages first and takeaways last." },
  { value: "data_analysis", label: "Data analysis", help: "Figures with units and dates, key figures first; the spreadsheet is offered first." },
  { value: "learning", label: "Learning", help: "Starts from the basics and builds up, in plain words." },
  { value: "decision_brief", label: "Decision brief", help: "Answer, options, evidence, risks and open questions. Every line is still cited." },
];

export const MAX_AUDIENCE_CHARS = 200;
export const MAX_WRITER_NOTE_CHARS = 500;

export function intentLabel(intent: Intent | undefined): string {
  return INTENTS.find((i) => i.value === intent)?.label ?? "General report";
}
