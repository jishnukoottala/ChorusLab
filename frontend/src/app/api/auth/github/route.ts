import { AUTH_MODE, OAUTH_STATE_COOKIE } from "@/lib/config";
import { publicOrigin } from "@/lib/github/origin";

export const dynamic = "force-dynamic";

/** Start GitHub sign-in: a one-time state value in a short-lived cookie, then off to GitHub. */
export async function GET(request: Request): Promise<Response> {
  if (AUTH_MODE !== "github") return Response.json({ detail: "Not found." }, { status: 404 });
  const clientId = process.env.GITHUB_CLIENT_ID;
  if (!clientId) return Response.json({ detail: "GitHub sign-in is not configured." }, { status: 500 });

  const state = Buffer.from(crypto.getRandomValues(new Uint8Array(32))).toString("base64url");
  const authorize = new URL("https://github.com/login/oauth/authorize");
  authorize.searchParams.set("client_id", clientId);
  authorize.searchParams.set("redirect_uri", new URL("/api/auth/github/callback", publicOrigin(request)).toString());
  authorize.searchParams.set("scope", "read:user user:email");
  authorize.searchParams.set("state", state);
  authorize.searchParams.set("allow_signup", "false");

  const secure = process.env.NODE_ENV === "production" ? "; Secure" : "";
  // Lax, not Strict: the cookie must come back on GitHub's redirect to our callback.
  const stateCookie =
    `${OAUTH_STATE_COOKIE}=${state}; Path=/api/auth/github; HttpOnly; SameSite=Lax; Max-Age=600${secure}`;
  return new Response(null, { status: 302, headers: { location: authorize.toString(), "set-cookie": stateCookie } });
}
