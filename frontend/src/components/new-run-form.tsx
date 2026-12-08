"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { api } from "@/lib/api";
import { parseDomains } from "@/lib/format";
import { automaticLabel, providerLabel } from "@/lib/providers";
import type { CreateRunInput, ProviderName, RunMode } from "@/lib/types";
import { SiteLists } from "./site-lists";
import { buttonClass, Card, ErrorMessage, fieldClass } from "./ui";

const PROVIDER_STORAGE_KEY = "llm-provider";
const AUTOMATIC = "auto";

const MODES: { value: RunMode; label: string; help: string }[] = [
  { value: "multi", label: "Multi-agent", help: "Planner, parallel researchers, writer and a critic that verifies every claim." },
  { value: "single", label: "Single-agent baseline", help: "One agent searches and writes. Useful as a comparison." },
];

export function NewRunForm() {
  const router = useRouter();
  const [topic, setTopic] = useState("");
  const [mode, setMode] = useState<RunMode>("multi");
  const [available, setAvailable] = useState<ProviderName[]>([]);
  const [provider, setProvider] = useState<ProviderName | typeof AUTOMATIC>(AUTOMATIC);
  const [approval, setApproval] = useState(false);
  const [maxCost, setMaxCost] = useState("");
  const [allowSites, setAllowSites] = useState("");
  const [blockSites, setBlockSites] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Offer only providers the server has keys for; restore the last choice if it is still valid.
  // If the status call fails the dropdown simply offers "Automatic".
  useEffect(() => {
    api
      .systemStatus()
      .then((status) => {
        const names = status.providers.map((p) => p.provider);
        setAvailable(names);
        const saved = window.localStorage.getItem(PROVIDER_STORAGE_KEY) as ProviderName | null;
        if (saved && names.includes(saved)) setProvider(saved);
      })
      .catch(() => undefined);
  }, []);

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
    const input: CreateRunInput = { topic: topic.trim(), mode, require_plan_approval: mode === "multi" && approval };
    if (provider !== AUTOMATIC) input.llm_provider = provider;
    if (maxCost) input.limits = { max_cost_usd: Number(maxCost) };
    if (parseDomains(allowSites).length) input.allow_domains = parseDomains(allowSites);
    if (parseDomains(blockSites).length) input.block_domains = parseDomains(blockSites);
    try {
      const run = await api.createRun(input);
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

        {mode === "multi" && (
          <label className="flex cursor-pointer items-start gap-2 text-sm">
            <input type="checkbox" checked={approval} onChange={(e) => setApproval(e.target.checked)} className="mt-1" />
            <span>
              <span className="font-medium">Let me review the plan first</span>
              <span className="block text-fg-muted">The run pauses after planning so you can edit or approve the sub-questions.</span>
            </span>
          </label>
        )}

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

        <SiteLists allow={allowSites} block={blockSites} onAllow={setAllowSites} onBlock={setBlockSites} />

        {error && <ErrorMessage>{error}</ErrorMessage>}
        <button type="submit" disabled={busy || topic.trim().length < 3} className={buttonClass()}>
          {busy ? "Starting…" : "Start research"}
        </button>
      </form>
    </Card>
  );
}
