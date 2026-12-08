import { describeEvent, formatTime, isProblem } from "@/lib/format";
import type { StreamState } from "@/lib/use-run-events";
import type { TraceEvent } from "@/lib/types";
import { Card } from "./ui";

const CONNECTION_TEXT: Record<StreamState, string> = {
  connecting: "Connecting to the live trace…",
  live: "Live",
  reconnecting: "Connection lost, reconnecting…",
  ended: "Trace complete",
};

/** Events that are pure bookkeeping would drown the signal, so they are collapsed away. */
const NOISY = new Set(["node_started", "node_finished"]);

export function TraceTimeline({ events, state }: { events: TraceEvent[]; state: StreamState }) {
  const visible = events.filter((e) => !NOISY.has(e.type));
  return (
    <Card title="Live trace" headingId="trace-heading">
      {/* Only this short sentence is announced to screen readers, not every event. */}
      <p role="status" className="mb-3 text-xs font-medium text-fg-muted">
        {CONNECTION_TEXT[state]}
      </p>
      {visible.length === 0 ? (
        <p className="text-sm text-fg-muted">Waiting for the first event…</p>
      ) : (
        <ol aria-label="Trace events, oldest first" className="max-h-[32rem] space-y-2 overflow-y-auto pr-1" tabIndex={0}>
          {visible.map((event) => (
            <li key={event.seq} className="text-sm">
              <div className="flex flex-wrap items-baseline gap-x-2">
                <time dateTime={event.ts} className="text-xs tabular-nums text-fg-muted">
                  {formatTime(event.ts)}
                </time>
                <span className="rounded bg-line px-1.5 py-0.5 font-mono text-xs text-fg-soft">{event.agent}</span>
                {isProblem(event) && <span className="text-xs font-semibold text-red-300">Problem</span>}
              </div>
              <p className={isProblem(event) ? "text-red-200" : "text-fg"}>{describeEvent(event)}</p>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}
