"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { login } from "@/lib/api";
import { buttonClass, ErrorMessage, fieldClass } from "@/components/ui";

export function LoginForm() {
  const router = useRouter();
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(token);
      router.replace("/");
      router.refresh();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <div>
        <label htmlFor="token" className="mb-1 block text-sm font-medium">
          API token
        </label>
        <input
          id="token"
          type="password"
          autoComplete="current-password"
          required
          value={token}
          onChange={(e) => setToken(e.target.value)}
          aria-describedby="token-help"
          className={fieldClass}
        />
        <p id="token-help" className="mt-1 text-xs text-fg-muted">
          One of the values in the backend&apos;s <code>API_TOKENS</code> setting. It is kept in an httpOnly cookie, never in page scripts.
        </p>
      </div>
      {error && <ErrorMessage>{error}</ErrorMessage>}
      <button type="submit" disabled={busy || !token.trim()} className={`${buttonClass()} w-full`}>
        {busy ? "Signing in…" : "Sign in"}
      </button>
    </form>
  );
}
