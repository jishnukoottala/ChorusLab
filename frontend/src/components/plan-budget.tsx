import { formatCost } from "@/lib/format";
import type { PlanEstimate } from "@/lib/types";
import { Notice } from "./ui";

/**
 * What the plan is likely to cost, against the run's limit (T-72). The server's estimate is for the plan as shown;
 * while the person adds or removes questions it moves by the per-question part, so the effect is visible at once.
 */
export function PlanBudget({ estimate, questions, shownQuestions }: { estimate: PlanEstimate; questions: number; shownQuestions: number }) {
  const typical = Math.max(0, estimate.typical_usd + (questions - shownQuestions) * estimate.per_question_usd);
  const ratio = estimate.typical_usd > 0 ? estimate.high_usd / estimate.typical_usd : 1;
  const high = typical * ratio;
  const overCap = high > estimate.cap_usd;

  return (
    <div className="mt-4 space-y-2 text-sm" aria-labelledby="plan-budget-heading" role="group">
      <h3 id="plan-budget-heading" className="font-medium">
        Cost
      </h3>
      <p>
        Estimated cost {formatCost(typical)} to {formatCost(high)}. Spent on planning so far {formatCost(estimate.spent_usd)}. This
        run&apos;s limit is {formatCost(estimate.cap_usd)}.
      </p>
      {overCap && (
        <Notice>
          This plan could cost more than the run&apos;s limit. If it does, the run stops early and you get a partial report. Removing a
          question lowers the estimate.
        </Notice>
      )}
      <p className="text-xs text-fg-muted">An estimate from past runs, not a quote.</p>
    </div>
  );
}
