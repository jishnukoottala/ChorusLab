import type { Metadata } from "next";
import { connection } from "next/server";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Research Team", template: "%s | Research Team" },
  description: "Multi-agent research assistant with verified, cited reports.",
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  // Render per request: the Content-Security-Policy nonce (src/proxy.ts) can only be applied to a page that is
  // rendered for that request, never to one prerendered at build time.
  await connection();
  return (
    <html lang="en">
      <body>
        {/* WCAG 2.4.1: let keyboard users bypass the header. */}
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded-lg focus:bg-primary focus:px-4 focus:py-2 focus:font-medium focus:text-on-primary"
        >
          Skip to main content
        </a>
        {children}
      </body>
    </html>
  );
}
