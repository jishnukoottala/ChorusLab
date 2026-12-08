# ADR-004: Browser authentication: a same-origin proxy with an httpOnly session cookie

- **Status:** Accepted
- **Date:** 2026-11-19
- **Deciders:** Jishnu (owner), with the engineering assistant
- **Requirements:** NFR-07, NFR-08, FR-07; assumption A1 (single user or small team, one API token per client, no per-user accounts)
- **Related:** ADR-003 (live trace is a server-sent events stream)

## Context

The API protects every `/api/*` route with a bearer token (constant-time comparison, fails closed,
rate-limited per token). The web UI is a Next.js app, so we must decide where that token lives in
the browser and how requests carry it.

Two constraints shape the answer:

- **NFR-07 says the browser must never see the token.** Anything readable by page JavaScript is
  exposed to any cross-site-scripting (XSS) bug.
- **The live trace uses SSE, and the browser's `EventSource` cannot set an `Authorization` header.**
  A browser holding the token itself would need a hand-rolled streaming `fetch` to read the trace.

## Options considered

This decision is **not scored with the matrix**: it is mostly a security requirement with one
clear way to meet it. The comparison is qualitative.

| Option | Verdict |
|---|---|
| **A. Token in `localStorage` or `sessionStorage`**, browser calls the API directly | Rejected. Violates NFR-07: any XSS can read and exfiltrate the token. Also needs CORS and a custom streaming reader for SSE |
| **B. Token baked into the frontend build** (a public environment variable) | Rejected. Ships the secret to every visitor |
| **C. Same-origin proxy (a backend-for-frontend) with an httpOnly session cookie** | Chosen. The token is never exposed to page scripts, and a plain `EventSource` works because the cookie rides along automatically |
| **D. Full user accounts or OIDC single sign-on** | Rejected for now. Out of scope for a single-user or small-team product (A1, multi-tenant accounts are excluded in the requirements). Revisit if multi-user is ever needed |

## Decision

We use **option C**, implemented inside the Next.js server:

1. **Login** (`POST /api/session`). The user pastes an API token. The server validates it against the
   backend (`GET /api/auth/check`) and, if accepted, stores it in a cookie that is
   `HttpOnly`, `SameSite=Strict`, `Path=/`, `Secure` in production, and expires after 8 hours.
   Logout (`DELETE /api/session`) clears the cookie.
2. **Proxy** (`/api/backend/[...path]`). The browser only ever talks to this route. It reads the
   cookie, adds `Authorization: Bearer ...` and forwards to the backend, streaming the response
   through so SSE works.
3. **Narrow by design.** The proxy forwards only `runs/*` and `system/*`, rejects any path segment
   that is not `[A-Za-z0-9._-]` or is `.` or `..`, and forwards only a short allow-list of request and
   response headers. The response is sent with `Cache-Control: no-cache, no-transform` so that
   compression cannot buffer the event stream.
4. **Expiry handling.** Any 401 from the API raises one event that a single `SessionWatcher`
   component turns into a redirect to `/login`.

The route group that holds the app pages also redirects to `/login` when no cookie is present. That
check is only a convenience; the real enforcement is always the backend's 401.

## Consequences

**Positive**
- The token is not readable by page JavaScript. Verified by an end-to-end test: `document.cookie` is empty after sign-in and the cookie is `httpOnly` with `SameSite=Strict`.
- SSE works with a standard `EventSource`, including automatic reconnection with `Last-Event-ID` for gap-free replay. An end-to-end test proves events arrive well inside the 15 s fallback poll, so the stream is not being buffered.
- Because the browser never calls the backend directly, the backend does not need to be reachable from the internet.

**Negative / costs we accept**
- **The Next.js server is now in the request path.** Every API call and the SSE stream cross an extra hop, and the frontend and backend must be deployed so the frontend can reach the backend (`BACKEND_URL`).
- **The cookie *is* the token.** There is no server-side session store, so there is no per-session revocation. "Logout" removes the cookie from that browser but does not invalidate the token. Invalidating a token means removing it from `API_TOKENS` on the backend (the setting accepts several tokens for rotation).
- **httpOnly stops token theft, not session abuse.** An XSS bug could not read the token, but script running on our origin could still make requests through the proxy while the user is signed in. Defence is therefore also about *preventing* XSS (see gaps below).
- One shared token per client means no per-user identity. Run ownership is a non-reversible fingerprint of the token, not a person (A1).

## Hardening added 2026-11-20 (T-16, T-17, T-44)

The gaps this ADR originally accepted are closed:

| Gap | What was done |
|---|---|
| No Content-Security-Policy | A per-request nonce policy set by `frontend/src/proxy.ts` (`lib/csp.ts`): `script-src 'self' 'nonce-...' 'strict-dynamic'`, `object-src 'none'`, `base-uri 'self'`, `form-action 'self'`, `frame-ancestors 'none'`, `connect-src 'self'`. Pages render per request, since a nonce cannot be applied to a prerendered page. The one loosening is `style-src-attr 'unsafe-inline'`, because the meters set bar widths with style attributes (they cannot run script) |
| CSRF relied on `SameSite=Strict` alone | Every state-changing proxy request, and login and logout, must be same-origin: the `Origin` header must match the host (`X-Forwarded-Host` first), or, with no `Origin`, Fetch-Metadata must not say cross-site. Clients that send neither (curl, server to server) pass, because only browsers can be tricked into sending a victim's cookie |
| Backend CORS still configured | `CORS_ORIGINS` defaults to empty. `/docs`, `/redoc` and `/openapi.json` are not served when `APP_ENV=production` |
| Failed guesses not throttled | `AUTH_FAILURES_PER_MINUTE` (default 10) wrong tokens per client address, then HTTP 429 with `Retry-After`. The lockout is checked **before** the token is compared and applies even to a valid token; otherwise 200 versus 429 would tell an attacker which guess was right. Only wrong tokens spend the allowance |
| Runs not scoped by owner | One dependency (`owned_run`) guards every `/runs/{id}` route; the list and its total are filtered. Another token's run and a missing run answer identically (404) |

**Decisions inside this change**

- *Client address.* The socket address is used unless `TRUST_FORWARDED_FOR=true`, in which case the **right-most**
  `X-Forwarded-For` entry is used (the one the nearest trusted proxy appended; entries to its left are client-controlled).
  Enable it only behind a proxy that appends the client address, otherwise a client can pick its own address and dodge the throttle.
  The Next.js proxy forwards the caller's address; without that, every visitor would look like the proxy and one person's typos would lock everyone out.
- *Ownership is the token.* The owner is a fingerprint of the bearer token. **Replacing** a token (instead of adding the new one beside
  the old) leaves its runs unreachable. Keep both tokens until you no longer need the old runs.
- *Spend ceilings stay global* (T-19): the money is shared, whoever started the run.

**Remaining gaps**

- No per-session revocation (the cookie is the token). Sign-out only clears the cookie.
- An attacker who keeps failing from an address can hold *that address* locked (it refills one attempt per 6 seconds at the default). It only hurts others who share the address.
- No dependency scan in CI (T-53). (A hostile Markdown report is now tested, T-18: `e2e/report-safety.spec.ts`. The test found that a link with an unsafe URL kept an empty `href`; such links now render as plain text.)

## Limits of this analysis

- The only automated security checks here are the cookie-attribute assertions and the proxy path allow-list test. There has been no penetration test or external review.
- The security of the report view also depends on the Markdown renderer producing no raw HTML and stripping unsafe URL schemes (the report text originates from untrusted web pages). That property comes from the renderer's defaults and has no dedicated test yet.

## Validation and when to revisit

- Revisit if more than one person needs separate identities, per-user history or revocation: that is option D (accounts or OIDC), and the proxy is the natural place to add it.
- Revisit when the app is deployed: confirm the `Secure` flag, the TLS terminator, and that streaming still works through whatever load balancer sits in front.

## Related

- Code: `frontend/src/app/api/session/route.ts`, `frontend/src/app/api/backend/[...path]/route.ts`, `frontend/src/components/session-watcher.tsx`, `backend/src/research_team/api/security.py`
- Tests: `frontend/e2e/auth.spec.ts` (cookie attributes, sign-out, path allow-list), `frontend/e2e/runs.spec.ts` (live trace not buffered), `backend/tests/api/test_api.py::test_auth_is_required_and_fails_closed`
