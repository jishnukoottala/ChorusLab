import type { ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "@/lib/api";
import type { Intent } from "@/lib/types";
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
  intent,
}: {
  runId: string;
  markdown: string;
  version?: number; // an earlier version is downloaded from its own address (ADR-009)
  toolbar?: ReactNode;
  intent?: Intent;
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
      <Downloads runId={runId} version={version} intent={intent} />
    </Card>
  );
}

/** Markdown for any version; PDF, Excel and CSV are built on the server from the latest one (ADR-009 part C). */
function Downloads({ runId, version, intent }: { runId: string; version?: number; intent?: Intent }) {
  const link = `${buttonClass("secondary")}`;
  if (version) {
    return (
      <div className="mt-4">
        <a href={api.versionUrl(runId, version)} download className={link}>
          Download Markdown (version {version})
        </a>
      </div>
    );
  }
  const files = [
    { href: api.exportUrl(runId, "report.pdf"), label: "PDF" },
    { href: api.reportUrl(runId), label: "Markdown" },
    { href: api.exportUrl(runId, "report.xlsx"), label: "Excel" },
    { href: api.exportUrl(runId, "claims.csv"), label: "Claims CSV" },
  ];
  if (intent === "data_analysis") files.unshift(...files.splice(2, 1)); // the spreadsheet first for analysts
  return (
    <nav aria-label="Download the report" className="mt-4 flex flex-wrap items-center gap-2">
      <span className="text-sm font-medium">Download:</span>
      {files.map((f) => (
        <a key={f.label} href={f.href} download className={link}>
          {f.label}
        </a>
      ))}
    </nav>
  );
}
