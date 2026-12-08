import { formatCost, formatTokens } from "@/lib/format";
import type { Limits } from "@/lib/types";
import { Card, Meter } from "./ui";

interface Spent {
  cost: number;
  tokens: number;
  steps: number;
}

export function UsagePanel({ spent, limits }: { spent: Spent; limits: Limits }) {
  return (
    <Card title="Budget" headingId="usage-heading">
      <div className="space-y-3">
        <Meter label="Cost" value={spent.cost} max={limits.max_cost_usd} shown={`${formatCost(spent.cost)} of ${formatCost(limits.max_cost_usd)}`} />
        <Meter label="Tokens" value={spent.tokens} max={limits.max_tokens} shown={`${formatTokens(spent.tokens)} of ${formatTokens(limits.max_tokens)}`} />
        <Meter label="Steps" value={spent.steps} max={limits.max_steps} shown={`${spent.steps} of ${limits.max_steps}`} />
      </div>
    </Card>
  );
}
