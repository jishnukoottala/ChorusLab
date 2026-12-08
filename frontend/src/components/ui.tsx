import { useId, type ReactNode } from "react";

/** Shared primitives, so the look of badges, buttons and errors lives in exactly one place. */

export function Badge({ classes, children }: { classes: string; children: ReactNode }) {
  return (
    <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-semibold ring-1 ring-inset ${classes}`}>
      {children}
    </span>
  );
}

const BUTTON_BASE =
  "inline-flex min-h-11 items-center justify-center gap-1.5 rounded-lg px-4 font-display text-sm font-medium transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-60";
const BUTTON_VARIANTS = {
  primary: "bg-primary text-on-primary hover:bg-primary-hover",
  secondary: "border border-line text-fg-soft hover:border-fg-muted hover:text-fg",
  danger: "border border-danger/50 text-danger hover:bg-danger/10",
} as const;

export const buttonClass = (variant: keyof typeof BUTTON_VARIANTS = "primary") => `${BUTTON_BASE} ${BUTTON_VARIANTS[variant]}`;

export function ErrorMessage({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-sm text-red-200">
      {children}
    </p>
  );
}

/** A calm heads-up that is not an error (for example, sources that were left out). */
export function Notice({ children }: { children: ReactNode }) {
  return (
    <p role="note" className="rounded-lg border border-amber-400/40 bg-amber-400/10 px-3 py-2 text-sm text-amber-200">
      {children}
    </p>
  );
}

export function Card({ title, headingId, children }: { title: string; headingId: string; children: ReactNode }) {
  return (
    <section aria-labelledby={headingId} className="rounded-xl border border-line bg-surface/70 p-5">
      <h2 id={headingId} className="mb-3 text-lg font-medium text-fg">
        {title}
      </h2>
      {children}
    </section>
  );
}

export const fieldClass =
  "block w-full rounded-lg border border-line bg-canvas/60 px-3 py-2 text-sm text-fg placeholder:text-fg-muted transition-colors duration-150 focus-visible:border-primary";

/** Small mono caption used for metadata and section eyebrows (the design's `label` style). */
export const eyebrowClass = "font-mono text-xs uppercase tracking-wide text-fg-muted";

/** A labelled progress bar that turns amber then red as it fills (used for run budgets and spend ceilings). */
export function Meter({ label, value, max, shown }: { label: string; value: number; max: number; shown: string }) {
  const labelId = useId();
  const percent = Math.min(100, Math.round((value / max) * 100));
  const bar = percent >= 90 ? "bg-red-400" : percent >= 70 ? "bg-amber-400" : "bg-primary";
  return (
    <div>
      <div className="mb-1 flex justify-between text-sm">
        <span id={labelId}>{label}</span>
        <span className="tabular-nums">{shown}</span>
      </div>
      <div
        role="progressbar"
        aria-labelledby={labelId}
        aria-valuemin={0}
        aria-valuemax={max}
        aria-valuenow={Math.min(value, max)}
        aria-valuetext={shown}
        className="h-2 overflow-hidden rounded-full bg-line"
      >
        <div className={`h-full ${bar}`} style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
}
