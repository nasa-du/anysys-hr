import type { CostStatsRowPublic } from "@/client"
import { Badge } from "@/components/ui/badge"

export type CostBudgetStatus = CostStatsRowPublic["status"]

export const COST_BUDGET_STATUS_LABELS: Record<CostBudgetStatus, string> = {
  none: "未设预算",
  normal: "正常",
  warn: "接近预警",
  over: "超预算",
}

/**
 * Three-state budget badge. ``none`` is 未设预算 (budget 0 or a deleted
 * center), ``warn`` is 接近预警, and ``over`` is 超预算 at exactly 100% or
 * above.
 */
export function BudgetStateBadge({
  status,
  testId,
}: {
  status: CostBudgetStatus
  testId?: string
}) {
  const variant =
    status === "over"
      ? "destructive"
      : status === "normal"
        ? "secondary"
        : "outline"
  const className =
    status === "warn"
      ? "border-amber-500/50 text-amber-700 dark:text-amber-400"
      : undefined
  return (
    <Badge
      variant={variant}
      className={className}
      data-testid={testId}
      data-status={status}
    >
      {COST_BUDGET_STATUS_LABELS[status]}
    </Badge>
  )
}
