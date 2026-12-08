/** Provider display names. One place, so the form, the run header and the tests agree. */

import type { ProviderName } from "./types";

export const PROVIDER_LABELS: Record<ProviderName, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  gemini: "Gemini",
};

export const providerLabel = (provider: string): string => PROVIDER_LABELS[provider as ProviderName] ?? provider;

/** What a run with no pinned provider means, in words: the failover chain, in order. */
export const automaticLabel = (available: ProviderName[]): string =>
  available.length > 1 ? `Automatic (${available.map(providerLabel).join(", then ")})` : "Automatic";
