import { NextRequest } from "next/server";
import { BACKEND_URL } from "@/lib/config";
import { backendAuthHeaders } from "@/lib/session";
import { clientAddressHeaders, crossOriginRefusal } from "@/lib/request-guards";

export const dynamic = "force-dynamic";
// The live trace is an SSE stream through this route. On Vercel a function is cut off at maxDuration
// (300 s is the Hobby ceiling), and the browser's EventSource reconnects with Last-Event-ID after that.
export const maxDuration = 300;

/**
 * Backend-for-frontend proxy: the browser never sees the API token. We read it from the
 * httpOnly session cookie, attach it as a bearer header and stream the response through
 * (this is what makes the SSE live trace work with plain EventSource).
 */
const ALLOWED_ROOTS = new Set(["runs", "system"]);
const SAFE_SEGMENT = /^[A-Za-z0-9._-]+$/;
const FORWARD_REQUEST_HEADERS = ["content-type", "accept", "last-event-id"];
const FORWARD_RESPONSE_HEADERS = ["content-type", "content-disposition", "retry-after", "x-request-id"];

// Plain JSON calls get a deadline so a sleeping or hung API (Render free plan cold start) answers with a clear
// 504 instead of holding the function until Vercel cuts it off. The SSE trace is long-lived and has none.
const REQUEST_TIMEOUT_MS = 25_000;

type Context = { params: Promise<{ path: string[] }> };

function isSafePath(path: string[]): boolean {
  const [root] = path;
  return (
    root !== undefined &&
    ALLOWED_ROOTS.has(root) &&
    path.every((segment) => SAFE_SEGMENT.test(segment) && segment !== "." && segment !== "..")
  );
}

async function forward(request: NextRequest, context: Context): Promise<Response> {
  const { path } = await context.params;
  if (!isSafePath(path)) return Response.json({ detail: "Not found." }, { status: 404 });
  if (request.method !== "GET") {
    const refusal = crossOriginRefusal(request);
    if (refusal) return refusal;
  }

  const auth = await backendAuthHeaders();
  if (!auth) return Response.json({ detail: "You are signed out." }, { status: 401 });

  const url = new URL(`/api/${path.join("/")}`, BACKEND_URL);
  url.search = request.nextUrl.search;
  const headers = new Headers({ ...auth, ...clientAddressHeaders(request) });
  for (const name of FORWARD_REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }

  const isStream = path[path.length - 1] === "events";
  const signal = isStream ? request.signal : AbortSignal.any([request.signal, AbortSignal.timeout(REQUEST_TIMEOUT_MS)]);

  let upstream: Response;
  try {
    upstream = await fetch(url, {
      method: request.method,
      headers,
      body: request.method === "GET" ? undefined : await request.text(),
      signal,
      cache: "no-store",
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "TimeoutError") {
      return Response.json(
        { detail: "The research backend is unavailable: it did not answer in time. It may be starting up; try again in a minute." },
        { status: 504 },
      );
    }
    return Response.json({ detail: "The API is unreachable." }, { status: 502 });
  }

  const responseHeaders = new Headers();
  for (const name of FORWARD_RESPONSE_HEADERS) {
    const value = upstream.headers.get(name);
    if (value) responseHeaders.set(name, value);
  }
  // "no-transform" stops compression middleware from buffering the event stream.
  responseHeaders.set("cache-control", "no-cache, no-transform");
  return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
}

export { forward as GET, forward as POST };
