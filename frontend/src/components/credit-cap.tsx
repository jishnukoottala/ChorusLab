import { formatCredits } from "@/lib/format";
import type { Credits } from "@/lib/types";
import { fieldClass } from "./ui";

/** The most a run may spend, in credits; the server applies the same rules (ADR-011). */
export function creditCapRange(credits: Credits): { min: number; max: number } {
  return { min: credits.min_run, max: Math.min(credits.max_run, Math.floor(credits.available)) };
}

/** Why a chosen cap is refused, in the words the form shows beside the field; null when it is fine. */
export function creditCapError(value: string, credits: Credits): string | null {
  const { min, max } = creditCapRange(credits);
  const n = Number(value);
  if (!value.trim() || !Number.isInteger(n)) return "Enter a whole number of credits.";
  if (n < min) return `You have to spend at least ${min} credits for a run.`;
  if (n > max) return max < credits.max_run ? `You have ${formatCredits(credits.available)} available.` : `A run can use at most ${max} credits.`;
  return null;
}

export function CreditCap({ credits, value, onChange }: { credits: Credits; value: string; onChange: (value: string) => void }) {
  const { min, max } = creditCapRange(credits);
  const error = creditCapError(value, credits);
  const [low, high] = credits.typical_run;
  return (
    <div>
      <p className="mb-2 text-sm">
        You have <span className="font-medium">{formatCredits(credits.available)}</span> available. A typical run uses {low} to {high} credits.
      </p>
      <label htmlFor="credit-cap" className="mb-1 block text-sm font-medium">
        Most this run may spend (credits)
      </label>
      <input
        id="credit-cap"
        type="number"
        inputMode="numeric"
        min={min}
        max={max}
        step={1}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-describedby="credit-cap-help"
        aria-invalid={error ? true : undefined}
        className={`${fieldClass} sm:w-40`}
      />
      <p id="credit-cap-help" className={`mt-1 text-xs ${error ? "text-danger" : "text-fg-muted"}`}>
        {error ?? `Between ${min} and ${max}. You pay only what the run uses; the rest stays in your balance.`}
      </p>
    </div>
  );
}
