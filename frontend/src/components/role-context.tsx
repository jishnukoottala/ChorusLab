"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import type { Role } from "@/lib/types";

/**
 * The caller's role, from GET /api/system/me (ADR-011). Until it is known, and if the call fails, the page shows the
 * regular user's view: it fails closed. This only hides admin parts; the server refuses and redacts them anyway.
 */
interface RoleState {
  role: Role;
  isAdmin: boolean;
  known: boolean;
}

const RoleContext = createContext<RoleState>({ role: "user", isAdmin: false, known: false });

export function RoleProvider({ children }: { children: ReactNode }) {
  const [role, setRole] = useState<RoleState>({ role: "user", isAdmin: false, known: false });
  useEffect(() => {
    api
      .me()
      .then((me) => setRole({ role: me.role, isAdmin: me.role === "admin", known: true }))
      .catch(() => setRole((r) => ({ ...r, known: true })));
  }, []);
  return <RoleContext.Provider value={role}>{children}</RoleContext.Provider>;
}

export const useRole = (): RoleState => useContext(RoleContext);

/** Renders its children for the admin only. */
export function AdminOnly({ children }: { children: ReactNode }) {
  return useRole().isAdmin ? <>{children}</> : null;
}
