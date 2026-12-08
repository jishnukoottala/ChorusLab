/**
 * Content-Security-Policy with a fresh nonce per request (T-16). Built here, applied by `src/proxy.ts`.
 *
 * `'strict-dynamic'` lets the nonce-carrying framework scripts load their own chunks, so no host list is needed
 * and injected markup without the nonce cannot execute. The one deliberate loosening is `style-src-attr`:
 * the usage and spend meters set a bar width with a style attribute, which a nonce cannot cover. Attribute
 * styles cannot run script, and `<style>` elements stay nonce-only.
 */
export function buildCsp(nonce: string, isDevelopment: boolean): string {
  const directives = [
    "default-src 'self'",
    // React's dev tooling needs eval to rebuild server stacks in the browser; never in production.
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${isDevelopment ? " 'unsafe-eval'" : ""}`,
    `style-src 'self' 'nonce-${nonce}'`,
    "style-src-attr 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self'",
    "connect-src 'self'", // the live trace is a same-origin EventSource through the proxy
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ];
  return directives.join("; ");
}

export function newNonce(): string {
  return Buffer.from(crypto.randomUUID()).toString("base64");
}
