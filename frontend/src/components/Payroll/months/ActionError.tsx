import type { ErrorDetail } from "@/client"
import { PayrollRunIssues } from "./RunIssues"

/** The last failed action's domain envelope, including persisted run detail. */
export function PayrollActionError({ error }: { error: ErrorDetail }) {
  return (
    <section
      className="rounded-lg border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm"
      data-testid="action-error"
      role="alert"
    >
      <div className="font-medium" data-testid="action-error-code">
        {error.code}：{error.message}
      </div>
      {error.calc_run_id && (
        <div className="mt-1 text-muted-foreground">
          核算批次已保留：{error.calc_run_id}
        </div>
      )}
      <div className="mt-2">
        <PayrollRunIssues
          testId="action-error"
          violations={error.violations}
          formulaErrors={error.formula_errors}
          blockers={error.blockers}
        />
      </div>
    </section>
  )
}
