"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";

/** After this many failures in a row, polling stops until the person retries (or the tab becomes visible again). */
export const MAX_CONSECUTIVE_FAILURES = 5;
/** Ceiling for the back-off between failed attempts. */
const MAX_BACKOFF_MS = 60_000;

/** A 4xx other than 408/429 will not fix itself by asking again (signed out, forbidden, not found). */
function isPermanent(error: unknown): boolean {
  return error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408 && error.status !== 429;
}

/** Delay before the next attempt: the normal interval while healthy, doubling per failure (capped) while not. */
export function nextDelay(intervalMs: number, failures: number): number {
  if (failures === 0) return intervalMs;
  return Math.min(intervalMs * 2 ** failures, MAX_BACKOFF_MS);
}

function currentInterval<T>(interval: number | ((latest: T | null) => number), latest: T | null): number {
  return typeof interval === "function" ? interval(latest) : interval;
}

/**
 * Run `load` now and then repeatedly while the tab is visible. Returns the latest value. `interval` may be a
 * function of the latest value, so a caller can poll fast only while something is still changing.
 *
 * One request at a time: the next one is scheduled only after the previous one settles, so a slow or
 * hanging API (for example a backend cold start) cannot pile up overlapping requests. Failures back off
 * exponentially, and after MAX_CONSECUTIVE_FAILURES (or one permanent 4xx) polling stops and `stopped`
 * is true; `refresh()` tries again and restarts polling.
 */
export function usePolling<T>(load: () => Promise<T>, interval: number | ((latest: T | null) => number)) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [stopped, setStopped] = useState(false);
  const loadRef = useRef(load);
  const intervalRef = useRef(interval);
  const latestRef = useRef<T | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inFlightRef = useRef(false);
  const failuresRef = useRef(0);
  const stoppedRef = useRef(false);
  const mountedRef = useRef(true);
  // The timer calls the latest `tick` through this ref (a callback cannot name itself before it is declared).
  const tickRef = useRef<() => Promise<void>>(async () => {});
  useEffect(() => {
    loadRef.current = load;
    intervalRef.current = interval;
  });

  const clearTimer = () => {
    if (timerRef.current !== null) clearTimeout(timerRef.current);
    timerRef.current = null;
  };

  const tick = useCallback(async () => {
    if (inFlightRef.current || !mountedRef.current) return;
    clearTimer();
    inFlightRef.current = true;
    try {
      const value = await loadRef.current();
      if (!mountedRef.current) return;
      failuresRef.current = 0;
      latestRef.current = value;
      setData(value);
      setError(null);
    } catch (e) {
      if (!mountedRef.current) return;
      failuresRef.current += 1;
      setError(e as Error);
      if (isPermanent(e) || failuresRef.current >= MAX_CONSECUTIVE_FAILURES) {
        stoppedRef.current = true;
        setStopped(true);
      }
    } finally {
      inFlightRef.current = false;
    }
    if (!mountedRef.current || stoppedRef.current) return;
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      if (document.visibilityState === "visible") void tickRef.current();
      // Hidden: no timer; the visibility listener resumes polling when the tab is shown again.
    }, nextDelay(currentInterval(intervalRef.current, latestRef.current), failuresRef.current));
  }, []);
  useEffect(() => {
    tickRef.current = tick;
  }, [tick]);

  /** Load now, and restart polling if it had stopped. */
  const refresh = useCallback(async () => {
    stoppedRef.current = false;
    setStopped(false);
    failuresRef.current = 0;
    await tick();
  }, [tick]);

  useEffect(() => {
    mountedRef.current = true;
    void tick();
    const onVisible = () => {
      if (document.visibilityState !== "visible") return;
      if (stoppedRef.current) void refresh();
      else if (timerRef.current === null) void tick();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      mountedRef.current = false;
      clearTimer();
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [tick, refresh]);

  return { data, error, stopped, refresh };
}
