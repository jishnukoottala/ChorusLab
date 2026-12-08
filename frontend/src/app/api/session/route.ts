import { NextRequest } from "next/server";
import { AUTH_MODE, BACKEND_URL, SESSION_MAX_AGE_SECONDS } from "@/lib/config";
import { sessionCookie } from "@/lib/session";
import { clientAddressHeaders, crossOriginRefusal } from "@/lib/request-guards";

export const dynamic = "force-dynamic";

/** Login: validate the token against the backend, then keep it in an httpOnly cookie. */
export async function POST(request: NextRequest): Promise<Response> {
  if (AUTH_MODE !== "token") return Response.json({ detail: "Sign in with GitHub." }, { status: 404 });
  const refusal = crossOriginRefusal(request); // a forged cross-site login would sign the victim in as the attacker
  if (refusal) return refusal;
  const body = (await request.json().catch(() => null)) as { token?: unknown } | null;
  const token = typeof body?.token === "string" ? body.token.trim() : "";
  if (!token) return Response.json({ detail: "Enter your API token." }, { status: 400 });

  let check: Response;
  try {
    check = await fetch(new URL("/api/auth/check", BACKEND_URL), {
      headers: { authorization: `Bearer ${token}`, ...clientAddressHeaders(request) },
      cache: "no-store",
    });
  } catch {
    return Response.json({ detail: "The API is unreachable. Is the backend running?" }, { status: 502 });
  }
  if (check.status === 401) return Response.json({ detail: "That token was not accepted." }, { status: 401 });
  if (check.status === 429) {
    return Response.json(
      { detail: "Too many failed sign-in attempts. Wait a minute, then try again." },
      { status: 429, headers: { "retry-after": check.headers.get("retry-after") ?? "60" } },
    );
  }
  if (!check.ok) return Response.json({ detail: `The API answered ${check.status}.` }, { status: 502 });

  const response = new Response(null, { status: 204 });
  response.headers.append("set-cookie", sessionCookie(token, SESSION_MAX_AGE_SECONDS));
  return response;
}

/** Logout. */
export async function DELETE(request: NextRequest): Promise<Response> {
  const refusal = crossOriginRefusal(request);
  if (refusal) return refusal;
  const response = new Response(null, { status: 204 });
  response.headers.append("set-cookie", sessionCookie("", 0));
  return response;
}
