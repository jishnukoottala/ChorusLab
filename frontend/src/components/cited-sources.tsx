import { siteName, webUrl } from "@/lib/format";
import type { SourceInfo } from "@/lib/types";
import { eyebrowClass } from "./ui";

/**
 * The sources a claim cites, by number, title and site, each opening in a new tab (T-75). Titles come from web pages,
 * so they are plain text (React escapes them), and only http(s) addresses become links.
 */
export function CitedSources({ ids, sources }: { ids: string[]; sources: Map<string, SourceInfo> }) {
  const cited = ids.map((id) => sources.get(id)).filter((s): s is SourceInfo => s !== undefined);
  if (cited.length === 0) return <p className={eyebrowClass}>Cited sources: none</p>;
  return (
    <div>
      <p className={eyebrowClass}>Cited sources</p>
      <ul className="mt-1 space-y-1">
        {cited.map((source) => {
          const url = webUrl(source.url);
          const label = `[${source.citation ?? "?"}] ${source.title}`;
          return (
            <li key={source.id} className="break-words">
              {url ? (
                <a href={url.href} target="_blank" rel="noopener noreferrer nofollow" className="text-primary underline">
                  {label}
                  <span className="sr-only"> (opens in a new tab)</span>
                </a>
              ) : (
                <span>{label}</span>
              )}
              {url && <span className="text-fg-muted">, {siteName(url)}</span>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
