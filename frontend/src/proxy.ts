import { NextRequest, NextResponse } from "next/server";
import { buildCsp, newNonce } from "@/lib/csp";

/** Sets a per-request Content-Security-Policy. Next reads the nonce from the request header and tags its scripts. */
export function proxy(request: NextRequest): NextResponse {
  const policy = buildCsp(newNonce(), process.env.NODE_ENV === "development");
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("content-security-policy", policy);
  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("content-security-policy", policy);
  return response;
}

export const config = {
  // Pages only: the JSON and event-stream routes under /api need no document policy, and static assets are cached.
  matcher: [
    {
      source: "/((?!api|_next/static|_next/image|favicon.ico).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
