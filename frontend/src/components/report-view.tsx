import type { ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "@/lib/api";
import { isCitationLink, remarkCitationLinks } from "@/lib/citations";
import { Card, buttonClass } from "./ui";

/**
 * The markdown is built by our backend, but its text originates from untrusted web pages.
 * react-markdown renders to React elements (no raw HTML) and strips unsafe URL schemes, and
 * we open links in a new tab without leaking the referrer.
 */
export function ReportView({
  runId,
  markdown,
  version,
  toolbar,
}: {
  runId: string;
  markdown: string;
  version?: number; // an earlier version is downloaded from its own address (ADR-009)
  toolbar?: ReactNode;
}) {
  return (
    <Card title="Report" headingId="report-heading">
      {toolbar}
      <article className="report max-w-none">
        <ReactMarkdown
          remarkPlugins={[remarkGfm, remarkCitationLinks]}
          components={{
            // react-markdown blanks an unsafe URL (javascript:, data:, ...) but still renders the anchor; a link with
            // no destination would reload this page in a new tab, so show its text instead.
            // A citation marker "[n]" jumps to source n in the list below (T-14): a same-page link, no new tab.
            a: ({ href, children }) =>
              isCitationLink(href) ? (
                <a href={href}>
                  {children}
                  <span className="sr-only"> (go to source {href?.replace("#source-", "")})</span>
                </a>
              ) : href ? (
                <a href={href} target="_blank" rel="noopener noreferrer nofollow">
                  {children}
                  <span className="sr-only"> (opens in a new tab)</span>
                </a>
              ) : (
                <span>{children}</span>
              ),
            // A wide table scrolls inside its own box instead of pushing the page sideways on a phone.
            table: ({ children }) => (
              <div className="table-wrap" tabIndex={0} role="region" aria-label="Table (scrolls sideways)">
                <table>{children}</table>
              </div>
            ),
            // The card already provides the page's h2 for this region; keep the document outline sane.
            h1: ({ children }) => <h3 className="!text-xl">{children}</h3>,
          }}
        >
          {markdown}
        </ReactMarkdown>
      </article>
      <a href={version ? api.versionUrl(runId, version) : api.reportUrl(runId)} download className={`${buttonClass("secondary")} mt-4`}>
        Download Markdown{version ? ` (version ${version})` : ""}
      </a>
    </Card>
  );
}
