/**
 * Server-only session handling for both sign-in modes (see AUTH_MODE in config.ts).
 *
 * GitHub mode keeps a signed session in the httpOnly cookie: base64url(JSON payload) + "." + base64url(HMAC-SHA256).
 * The payload names the GitHub account id; the backend token never leaves the server.
 */
import { cookies } from "next/headers";
import { AUTH_MODE, SESSION_MAX_AGE_SECONDS, TOKEN_COOKIE } from "@/lib/config";

export type GitHubSession = { sub: string; login: string; exp: number };

const encoder = new TextEncoder();

function required(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is not set`);
  return value;
}

function base64url(bytes: Uint8Array): string {
  return Buffer.from(bytes).toString("base64url");
}

async function hmacKey(): Promise<CryptoKey> {
  const secret = required("SESSION_SECRET");
  if (secret.length < 32) throw new Error("SESSION_SECRET must be at least 32 characters");
  return crypto.subtle.importKey("raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, [
    "sign",
    "verify",
  ]);
}

export async function signSession(id: number, login: string): Promise<string> {
  const exp = Math.floor(Date.now() / 1000) + SESSION_MAX_AGE_SECONDS;
  const payload: GitHubSession = { sub: `gh:${id}`, login, exp };
  const body = base64url(encoder.encode(JSON.stringify(payload)));
  const signature = await crypto.subtle.sign("HMAC", await hmacKey(), encoder.encode(body));
  return `${body}.${base64url(new Uint8Array(signature))}`;
}

export async function verifySession(value: string | undefined): Promise<GitHubSession | null> {
  if (!value) return null;
  const [body, signature, extra] = value.split(".");
  if (!body || !signature || extra !== undefined) return null;
  const valid = await crypto.subtle.verify(
    "HMAC",
    await hmacKey(),
    Buffer.from(signature, "base64url"),
    encoder.encode(body),
  );
  if (!valid) return null;
  try {
    const payload = JSON.parse(Buffer.from(body, "base64url").toString("utf8")) as GitHubSession;
    if (typeof payload.sub !== "string" || !/^gh:[0-9]{1,20}$/.test(payload.sub)) return null;
    return payload.exp > Date.now() / 1000 ? payload : null;
  } catch {
    return null;
  }
}

/** Headers that authenticate this browser session to the backend, or null when signed out. */
export async function backendAuthHeaders(): Promise<Record<string, string> | null> {
  const value = (await cookies()).get(TOKEN_COOKIE)?.value;
  if (AUTH_MODE === "token") return value ? { authorization: `Bearer ${value}` } : null;
  const session = await verifySession(value);
  if (!session) return null;
  const headers: Record<string, string> = {
    authorization: `Bearer ${required("BACKEND_PROXY_TOKEN")}`,
    "x-choruslab-user": session.sub,
  };
  // Display only: the backend files runs under the account id above, never under the login (which can change).
  if (typeof session.login === "string" && /^[A-Za-z0-9-]{1,39}$/.test(session.login)) {
    headers["x-choruslab-login"] = session.login;
  }
  return headers;
}

export async function isSignedIn(): Promise<boolean> {
  return (await backendAuthHeaders()) !== null;
}

export function sessionCookie(value: string, maxAge: number): string {
  const secure = process.env.NODE_ENV === "production" ? "; Secure" : "";
  return `${TOKEN_COOKIE}=${encodeURIComponent(value)}; Path=/; HttpOnly; SameSite=Strict; Max-Age=${maxAge}${secure}`;
}
