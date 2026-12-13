"use client";

import { useEffect, useState } from "react";
import type { TraceEvent } from "./types";

export type StreamState = "connecting" | "live" | "reconnecting" | "ended";

/**
 * Subscribe to a run's SSE trace. The browser's EventSource reconnects on its own and sends
 * Last-Event-ID, which the backend uses to replay anything missed (gap-free by `seq`).
 */
export function useRunEvents(runId: string, generation = 0) {
  const [events, setEvents] = useState<TraceEvent[]>([]);
  const [state, setState] = useState<StreamState>("connecting");

  useEffect(() => {
    const source = new EventSource(`/api/backend/runs/${runId}/events`);
    source.onopen = () => setState("live");
    source.onerror = () => setState(source.readyState === EventSource.CLOSED ? "ended" : "reconnecting");
    source.onmessage = (message: MessageEvent<string>) => {
      const event = JSON.parse(message.data) as TraceEvent;
      setEvents((previous) => (previous.some((e) => e.seq === event.seq) ? previous : [...previous, event]));
    };
    // The server closes after "end"; closing here stops EventSource from reconnecting forever.
    source.addEventListener("end", () => {
      source.close();
      setState("ended");
    });
    return () => source.close();
    // `generation` re-opens an ended stream when a finished run starts again (a follow-up round, ADR-009); the
    // replay is de-duplicated by seq.
  }, [runId, generation]);

  return { events, state };
}
