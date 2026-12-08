"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { SESSION_EXPIRED_EVENT } from "@/lib/api";

/** Sends the user to /login when any API call reports an expired or invalid session. */
export function SessionWatcher() {
  const router = useRouter();
  useEffect(() => {
    const onExpired = () => router.replace("/login");
    window.addEventListener(SESSION_EXPIRED_EVENT, onExpired);
    return () => window.removeEventListener(SESSION_EXPIRED_EVENT, onExpired);
  }, [router]);
  return null;
}
