/** Guards shared by the server-side proxy routes (T-16, T-17). */

/**
 * CSRF defence in depth: the session cookie is already SameSite=Strict, and this refuses a state-changing
 * request whose Origin (or, if absent, Fetch-Metadata) says it came from another site. Requests with neither
 * header (curl, server-to-server) are allowed: only browsers can be tricked into sending a victim's cookie.
 */
export function crossOriginRefusal(request: Request): Response | null {
  const origin = request.headers.get("origin");
  // Behind a reverse proxy the public host arrives in X-Forwarded-Host; a cross-site page cannot forge either header.
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host");
  let sameOrigin: boolean;
  if (origin !== null) {
    try {
      sameOrigin = new URL(origin).host === host;
    } catch {
      sameOrigin = false;
    }
  } else {
    const site = request.headers.get("sec-fetch-site");
    sameOrigin = site === null || site === "same-origin" || site === "none";
  }
  return sameOrigin ? null : Response.json({ detail: "Cross-origin request refused." }, { status: 403 });
}

/**
 * Pass the caller's address on to the API, whose failed-login throttle is keyed by client address.
 * Without this every visitor looks like the proxy and one person's typos would lock everyone out.
 * (The API only honours it when TRUST_FORWARDED_FOR is set.)
 */
export function clientAddressHeaders(request: Request): Record<string, string> {
  const forwarded = request.headers.get("x-forwarded-for");
  return forwarded ? { "x-forwarded-for": forwarded } : {};
}
