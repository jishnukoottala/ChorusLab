"use client";

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import type { Credits, Role } from "@/lib/types";

/**
 * The caller's role and, for a regular user, their credits, from GET /api/system/me (ADR-011). Until the role is known,
 * and if the call fails, the page shows the regular user's view: it fails closed. This only hides admin parts; the
 * server refuses and redacts them anyway.
 */
interface RoleState {
  role: Role;
  isAdmin: boolean;
  known: boolean;
  credits: Credits | null;
  refresh: () => Promise<void>;
}

const RoleContext = createContext<RoleState>({ role: "user", isAdmin: false, known: false, credits: null, refresh: async () => undefined });

export function RoleProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Omit<RoleState, "refresh">>({ role: "user", isAdmin: false, known: false, credits: null });
  const load = useCallback(
    () =>
      api.me().then(
        (answer) => setMe({ role: answer.role, isAdmin: answer.role === "admin", known: true, credits: answer.credits ?? null }),
        () => setMe((m) => ({ ...m, known: true })),
      ),
    [],
  );
  const refresh = useCallback(async () => load(), [load]);
  useEffect(() => {
    void load(); // the state is set when the answer arrives, not during the effect
  }, [load]);
  return <RoleContext.Provider value={{ ...me, refresh }}>{children}</RoleContext.Provider>;
}

export const useRole = (): RoleState => useContext(RoleContext);

/** Renders its children for the admin only. */
export function AdminOnly({ children }: { children: ReactNode }) {
  return useRole().isAdmin ? <>{children}</> : null;
}
