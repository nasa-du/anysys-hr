import type { RecalcAllPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { PAYROLL_RECALC_OUTCOME_LABELS } from "@/lib/payroll-enums"

/** Per-month outcomes of the company-level recalculation action. */
export function PayrollRecalcAllResult({
  result,
}: {
  result: RecalcAllPublic
}) {
  return (
    <section
      className="rounded-lg border bg-card px-4 py-3"
      data-testid="recalc-all-result"
    >
      <h2 className="font-semibold">全部重算结果</h2>
      <ul className="mt-2 space-y-1 text-sm">
        {(result.data ?? []).map((item) => (
          <li key={item.month} className="flex flex-wrap gap-2">
            <span className="font-medium">{item.month}</span>
            <Badge variant="outline">
              {PAYROLL_RECALC_OUTCOME_LABELS[item.outcome]}
            </Badge>
            {item.error_code && (
              <span className="text-destructive">{item.error_code}</span>
            )}
            {item.message && (
              <span className="text-muted-foreground">{item.message}</span>
            )}
            {item.hint && (
              <span className="text-muted-foreground">· {item.hint}</span>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}
