import { STATUS_META } from "@/lib/format";
import type { RunStatus } from "@/lib/types";
import { Badge } from "./ui";

export function StatusBadge({ status }: { status: RunStatus }) {
  const meta = STATUS_META[status] ?? { label: status, classes: STATUS_META.pending.classes };
  return <Badge classes={meta.classes}>{meta.label}</Badge>;
}
