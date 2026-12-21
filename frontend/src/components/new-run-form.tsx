"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { api } from "@/lib/api";
import { formatCredits, parseDomains } from "@/lib/format";
import { INTENTS, MAX_AUDIENCE_CHARS, MAX_WRITER_NOTE_CHARS } from "@/lib/intents";
import { automaticLabel, providerLabel } from "@/lib/providers";
import type { CreateRunInput, Intent, ProviderName, RunMode } from "@/lib/types";
import { CreditCap, creditCapError, creditCapRange } from "./credit-cap";
import { useRole } from "./role-context";
import { SiteLists } from "./site-lists";
import { buttonClass, Card, ErrorMessage, fieldClass } from "./ui";

const PROVIDER_STORAGE_KEY = "llm-provider";
const AUTOMATIC = "auto";

const MODES: { value: RunMode; label: string; help: string }[] = [
  { value: "multi", label: "Multi-agent", help: "Planner, your review of the plan, parallel researchers, writer and a critic that verifies every claim." },
  { value: "single", label: "Single-agent baseline", help: "One agent searches and writes. Useful as a comparison." },
];

export function NewRunForm() {
  const router = useRouter();
  // Mode, provider and the USD cap are the admin's (ADR-011): a user's run is always multi-agent with plan review,
  // and the server refuses those fields from a user with 403, so they are neither shown nor sent.
  const { isAdmin, credits, refresh: refreshCredits } = useRole();
  // A regular user's run is paid in credits: they choose the most it may spend (ADR-011). Empty = not touched yet,
  // which shows the most they may choose.
  const [creditCap, setCreditCap] = useState("");
  const capRange = credits ? creditCapRange(credits) : null;
  const capValue = creditCap || (capRange ? String(capRange.max) : "");
  const outOfCredits = !isAdmin && credits !== null && capRange !== null && capRange.max < capRange.min;
  const capError = !isAdmin && credits && !outOfCredits ? creditCapError(capValue, credits) : null;
  const [topic, setTopic] = useState("");
  const [mode, setMode] = useState<RunMode>("multi");
  const [intent, setIntent] = useState<Intent>("general");
  const [audience, setAudience] = useState("");
  const [writerNote, setWriterNote] = useState("");
  const [available, setAvailable] = useState<ProviderName[]>([]);
  const [provider, setProvider] = useState<ProviderName | typeof AUTOMATIC>(AUTOMATIC);
  const [maxCost, setMaxCost] = useState("");
  const [allowSites, setAllowSites] = useState("");
  const [blockSites, setBlockSites] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Offer only providers the server has keys for; restore the last choice if it is still valid.
  // If the status call fails the dropdown simply offers "Automatic".
  useEffect(() => {
    if (!isAdmin) return; // the status route is admin only
    api
      .systemStatus()
      .then((status) => {
        const names = status.providers.map((p) => p.provider);
        setAvailable(names);
        const saved = window.localStorage.getItem(PROVIDER_STORAGE_KEY) as ProviderName | null;
        if (saved && names.includes(saved)) setProvider(saved);
      })
      .catch(() => undefined);
  }, [isAdmin]);

  function chooseProvider(value: string) {
    const next = value as ProviderName | typeof AUTOMATIC;
    setProvider(next);
    if (next === AUTOMATIC) window.localStorage.removeItem(PROVIDER_STORAGE_KEY);
    else window.localStorage.setItem(PROVIDER_STORAGE_KEY, next);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    // Multi-agent runs always pause for plan review (ADR-008); single mode has no plan.
    const input: CreateRunInput = isAdmin ? { topic: topic.trim(), mode, require_plan_approval: mode === "multi" } : { topic: topic.trim() };
    if (intent !== "general") input.intent = intent;
    if (audience.trim()) input.audience = audience.trim();
    if (writerNote.trim()) input.writer_note = writerNote.trim();
    if (isAdmin && provider !== AUTOMATIC) input.llm_provider = provider;
    if (isAdmin && maxCost) input.limits = { max_cost_usd: Number(maxCost) };
    if (!isAdmin && credits) input.credit_cap = Number(capValue);
    if (parseDomains(allowSites).length) input.allow_domains = parseDomains(allowSites);
    if (parseDomains(blockSites).length) input.block_domains = parseDomains(blockSites);
    try {
      const run = await api.createRun(input);
      void refreshCredits();
      router.push(`/runs/${run.id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <Card title="Start a research run" headingId="new-run-heading">
      <form onSubmit={submit} className="space-y-4">
        <div>
          <label htmlFor="topic" className="mb-1 block text-sm font-medium">
            Research topic
          </label>
          <textarea
            id="topic"
            required
            minLength={3}
            maxLength={500}
            rows={3}
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            placeholder="e.g. How effective are heat pumps in cold climates?"
            className={fieldClass}
          />
        </div>

        <fieldset>
          <legend className="mb-1 text-sm font-medium">What is the report for? (optional)</legend>
          <div className="space-y-2">
            {INTENTS.map((i) => (
              <label key={i.value} className="flex min-h-6 cursor-pointer items-start gap-2 text-sm">
                <input
                  type="radio"
                  name="intent"
                  value={i.value}
                  checked={intent === i.value}
                  onChange={() => setIntent(i.value)}
                  aria-labelledby={`intent-${i.value}`}
                  aria-describedby={`intent-${i.value}-help`}
                  className="mt-1"
                />
                <span>
                  <span id={`intent-${i.value}`} className="font-medium">
                    {i.label}
                  </span>
                  <span id={`intent-${i.value}-help`} className="block text-fg-muted">
                    {i.help}
                  </span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>

        <div>
          <label htmlFor="audience" className="mb-1 block text-sm font-medium">
            Who will read it? (optional)
          </label>
          <input
            id="audience"
            type="text"
            maxLength={MAX_AUDIENCE_CHARS}
            value={audience}
            onChange={(e) => setAudience(e.target.value)}
            placeholder="e.g. the board of a small clinic"
            aria-describedby="audience-help"
            className={fieldClass}
          />
          <p id="audience-help" className="mt-1 text-xs text-fg-muted">
            The purpose and audience shape the plan and the report, and cannot be changed once the run starts.
          </p>
        </div>

        <div>
          <label htmlFor="writer-note" className="mb-1 block text-sm font-medium">
            Note to the report writer (optional)
          </label>
          <textarea
            id="writer-note"
            maxLength={MAX_WRITER_NOTE_CHARS}
            rows={2}
            value={writerNote}
            onChange={(e) => setWriterNote(e.target.value)}
            placeholder={'e.g. Start with a section called "Costs" and include a short glossary.'}
            aria-describedby="writer-note-help"
            className={fieldClass}
          />
          <p id="writer-note-help" className="mt-1 text-xs text-fg-muted">
            Sections, order or content you want. The planner and the writer follow it where the evidence allows; every
            sentence is still cited. At most {MAX_WRITER_NOTE_CHARS} characters.
          </p>
        </div>

        {isAdmin && (
          <>
            <fieldset>
              <legend className="mb-1 text-sm font-medium">Mode</legend>
              <div className="space-y-2">
                {MODES.map((m) => (
                  <label key={m.value} className="flex min-h-6 cursor-pointer items-start gap-2 text-sm">
                    <input type="radio" name="mode" value={m.value} checked={mode === m.value} onChange={() => setMode(m.value)} className="mt-1" />
                    <span>
                      <span className="font-medium">{m.label}</span>
                      <span className="block text-fg-muted">{m.help}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
          </>
        )}

        {(!isAdmin || mode === "multi") && (
          <p className="text-sm text-fg-muted">
            The run pauses after planning so you can review the plan, edit it or send it back to the planner. Nothing is researched until
            you approve.
          </p>
        )}

        {isAdmin && (
          <>
            <div>
              <label htmlFor="llm-provider" className="mb-1 block text-sm font-medium">
                Model provider
              </label>
              <select
                id="llm-provider"
                value={provider}
                onChange={(e) => chooseProvider(e.target.value)}
                aria-describedby="llm-provider-help"
                className={`${fieldClass} sm:w-72`}
              >
                <option value={AUTOMATIC}>{automaticLabel(available)}</option>
                {available.map((name) => (
                  <option key={name} value={name}>
                    {providerLabel(name)} only
                  </option>
                ))}
              </select>
              <p id="llm-provider-help" className="mt-1 text-xs text-fg-muted">
                Picking one provider uses only that provider, with no failover. Handy when another one is slow or
                unavailable.
              </p>
            </div>

            <div>
              <label htmlFor="max-cost" className="mb-1 block text-sm font-medium">
                Cost cap in USD (optional)
              </label>
              <input
                id="max-cost"
                type="number"
                inputMode="decimal"
                min="0.01"
                step="0.01"
                value={maxCost}
                onChange={(e) => setMaxCost(e.target.value)}
                aria-describedby="max-cost-help"
                className={`${fieldClass} sm:w-40`}
              />
              <p id="max-cost-help" className="mt-1 text-xs text-fg-muted">
                You can only lower the server&apos;s limit, never raise it.
              </p>
            </div>
          </>
        )}

        {!isAdmin && credits && !outOfCredits && <CreditCap credits={credits} value={capValue} onChange={setCreditCap} />}

        <SiteLists allow={allowSites} block={blockSites} onAllow={setAllowSites} onBlock={setBlockSites} />

        {error && <ErrorMessage>{error}</ErrorMessage>}
        {outOfCredits ? (
          <p role="status" className="text-sm">
            You are out of credits ({formatCredits(credits.available)} available). Ask the admin to add more.
          </p>
        ) : (
          <button type="submit" disabled={busy || topic.trim().length < 3 || capError !== null} className={buttonClass()}>
            {busy ? "Starting…" : "Start research"}
          </button>
        )}
      </form>
    </Card>
  );
}
