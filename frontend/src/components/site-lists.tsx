"use client";

interface Props {
  allow: string;
  block: string;
  onAllow: (text: string) => void;
  onBlock: (text: string) => void;
}

function SiteField(props: { id: string; label: string; help: string; value: string; onChange: (text: string) => void }) {
  return (
    <div>
      <label htmlFor={props.id} className="mb-1 block text-sm font-medium">
        {props.label}
      </label>
      <textarea
        id={props.id}
        rows={2}
        value={props.value}
        onChange={(e) => props.onChange(e.target.value)}
        aria-describedby={`${props.id}-help`}
        placeholder="e.g. arxiv.org, nih.gov"
        spellCheck={false}
        autoCapitalize="none"
        autoComplete="off"
        className="block w-full rounded-lg border border-line bg-canvas/60 px-3 py-2 font-mono text-sm text-fg placeholder:text-fg-muted transition-colors duration-150 focus-visible:border-primary"
      />
      <p id={`${props.id}-help`} className="mt-1 text-xs text-fg-muted">
        {props.help}
      </p>
    </div>
  );
}

/** Optional site restrictions. A native disclosure: keyboard operable and announced by screen readers, with no script. */
export function SiteLists({ allow, block, onAllow, onBlock }: Props) {
  return (
    <details className="rounded-lg border border-line px-3 py-2">
      <summary className="cursor-pointer text-sm font-medium">Advanced: choose which sites to use</summary>
      <div className="mt-3 space-y-4">
        <SiteField
          id="allow-domains"
          label="Only use these sites"
          value={allow}
          onChange={onAllow}
          help="Separate with commas or new lines. Just the name, like arxiv.org. Subdomains count too. If nothing is found there, the run says so and does not fall back to the rest of the web."
        />
        <SiteField
          id="block-domains"
          label="Never use these sites"
          value={block}
          onChange={onBlock}
          help="Same format. A blocked site wins over the list above."
        />
      </div>
    </details>
  );
}
