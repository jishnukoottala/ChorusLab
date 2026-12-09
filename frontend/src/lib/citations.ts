/**
 * T-14: turn each citation marker "[n]" in the report text into a jump to source n in the report's "Sources" list.
 * A small remark plugin over the Markdown tree (no extra dependency). Only numbers that exist in the list become
 * links, link targets are same-page anchors ("#source-n"), and text inside existing links or code is left alone.
 */

interface MdNode {
  type: string;
  value?: string;
  depth?: number;
  start?: number | null;
  ordered?: boolean | null;
  url?: string;
  children?: MdNode[];
  data?: { hProperties?: Record<string, unknown> };
}

export const SOURCES_HEADING = "Sources";
export const sourceAnchor = (n: number) => `source-${n}`;
const MARKER = /\[(\d{1,3})\]/g;

const textOf = (node: MdNode): string => node.value ?? (node.children ?? []).map(textOf).join("");

/** Give each entry of the list under the "Sources" heading an id, and return how many there are. */
function tagSources(root: MdNode): number {
  const children = root.children ?? [];
  const heading = children.findIndex((n) => n.type === "heading" && n.depth === 2 && textOf(n).trim() === SOURCES_HEADING);
  const list = heading >= 0 ? children.slice(heading + 1).find((n) => n.type === "list") : undefined;
  if (!list?.ordered) return 0;
  const start = list.start ?? 1;
  (list.children ?? []).forEach((item, index) => {
    item.data = { ...item.data, hProperties: { ...item.data?.hProperties, id: sourceAnchor(start + index), tabIndex: -1 } };
  });
  return start + (list.children?.length ?? 0) - 1;
}

function linkMarkers(node: MdNode, highest: number): void {
  if (!node.children || node.type === "link" || node.type === "code" || node.type === "inlineCode") return;
  node.children = node.children.flatMap((child): MdNode[] => {
    if (child.type !== "text" || !child.value) {
      linkMarkers(child, highest);
      return [child];
    }
    const parts: MdNode[] = [];
    let last = 0;
    for (const match of child.value.matchAll(MARKER)) {
      const n = Number(match[1]);
      if (n < 1 || n > highest) continue;
      if (match.index > last) parts.push({ type: "text", value: child.value.slice(last, match.index) });
      parts.push({ type: "link", url: `#${sourceAnchor(n)}`, children: [{ type: "text", value: match[0] }] });
      last = match.index + match[0].length;
    }
    if (parts.length === 0) return [child];
    if (last < child.value.length) parts.push({ type: "text", value: child.value.slice(last) });
    return parts;
  });
}

export function remarkCitationLinks() {
  return (tree: MdNode) => {
    const highest = tagSources(tree);
    if (highest > 0) linkMarkers(tree, highest);
  };
}

export const isCitationLink = (href: string | undefined): boolean => !!href && /^#source-\d+$/.test(href);
