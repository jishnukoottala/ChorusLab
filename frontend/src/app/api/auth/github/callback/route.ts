import { cookies } from "next/headers";
import { AUTH_MODE, OAUTH_STATE_COOKIE, SESSION_MAX_AGE_SECONDS } from "@/lib/config";
import { isAllowed } from "@/lib/github/allowlist";
import { sessionCookie, signSession } from "@/lib/session";
import { publicOrigin } from "@/lib/github/origin";

export const dynamic = "force-dynamic";

type GitHubUser = { id: number; login: string };
type GitHubEmail = { email: string; verified: boolean };

/** GitHub sends the person back here with ?code&state. Check state, look the person up, apply the allowlist. */
export async function GET(request: Request): Promise<Response> {
  if (AUTH_MODE !== "github") return Response.json({ detail: "Not found." }, { status: 404 });
  const params = new URL(request.url).searchParams;
  const code = params.get("code");
  const state = params.get("state");
  const expected = (await cookies()).get(OAUTH_STATE_COOKIE)?.value;
  if (!code || !state || !expected || state !== expected) return back(request, "expired");

  const tokenResponse = await fetch("https://github.com/login/oauth/access_token", {
    method: "POST",
    headers: { accept: "application/json", "content-type": "application/json" },
    body: JSON.stringify({
      client_id: process.env.GITHUB_CLIENT_ID,
      client_secret: process.env.GITHUB_CLIENT_SECRET,
      code,
      redirect_uri: new URL("/api/auth/github/callback", publicOrigin(request)).toString(),
    }),
    cache: "no-store",
  }).catch(() => null);
  const accessToken = tokenResponse?.ok
    ? ((await tokenResponse.json()) as { access_token?: string }).access_token
    : undefined;
  if (!accessToken) return back(request, "github");

  const github = { authorization: `Bearer ${accessToken}`, accept: "application/vnd.github+json" };
  const [userResponse, emailsResponse] = await Promise.all([
    fetch("https://api.github.com/user", { headers: github, cache: "no-store" }),
    fetch("https://api.github.com/user/emails", { headers: github, cache: "no-store" }),
  ]);
  if (!userResponse.ok) return back(request, "github");
  const user = (await userResponse.json()) as GitHubUser;
  const emails = emailsResponse.ok ? ((await emailsResponse.json()) as GitHubEmail[]) : [];
  const verified = emails.filter((e) => e.verified).map((e) => e.email);
  // The GitHub access token is not kept: it was only needed to learn who this is.
  if (!isAllowed(user.login, verified)) return back(request, "not-invited");

  const session = await signSession(user.id, user.login);
  // A small same-origin page instead of a 302: the SameSite=Strict session cookie is not sent on a redirect
  // chain that started at github.com, so a direct redirect would land on "/" looking signed out.
  const headers = new Headers({ "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
  headers.append("set-cookie", sessionCookie(session, SESSION_MAX_AGE_SECONDS));
  headers.append("set-cookie", `${OAUTH_STATE_COOKIE}=; Path=/api/auth/github; HttpOnly; SameSite=Lax; Max-Age=0`);
  return new Response('<!doctype html><meta http-equiv="refresh" content="0;url=/"><title>Signing in</title>', {
    status: 200,
    headers,
  });
}

function back(request: Request, error: string): Response {
  return Response.redirect(new URL(`/login?error=${error}`, publicOrigin(request)), 302);
}
