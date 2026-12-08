/** Server-side configuration (never imported by client components). */
export const BACKEND_URL = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";
export const TOKEN_COOKIE = "rt_session";
export const SESSION_MAX_AGE_SECONDS = 60 * 60 * 8;

/**
 * How people sign in. "token" (default, local and E2E): paste one of the backend's API_TOKENS.
 * "github": invite-only GitHub sign-in; the server alone holds BACKEND_PROXY_TOKEN and names the person to the API.
 */
export const AUTH_MODE: "token" | "github" = process.env.AUTH_MODE === "github" ? "github" : "token";
export const OAUTH_STATE_COOKIE = "rt_oauth_state";
