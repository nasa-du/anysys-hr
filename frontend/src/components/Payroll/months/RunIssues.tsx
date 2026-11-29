import type {
  Blocker,
  ConsistencyViolationPublic,
  FormulaErrorPublic,
} from "@/client"

interface RunIssuesProps {
  testId: string
  violations?: ConsistencyViolationPublic[]
  formulaErrors?: FormulaErrorPublic[]
  blockers?: Blocker[]
  violationCount?: number
  formulaErrorCount?: number
  blockerCount?: number
}

/** Persisted violations, formula errors, and blocker entries of a run. */
export function PayrollRunIssues({
  testId,
  violations = [],
  formulaErrors = [],
  blockers = [],
  violationCount,
  formulaErrorCount,
  blockerCount,
}: RunIssuesProps) {
  return (
    <>
      {violations.length > 0 && (
        <section data-testid={`${testId}-violations`}>
          <h3 className="mb-1 font-semibold">
            一致性校验（{violationCount ?? violations.length}）
          </h3>
          <ul className="space-y-1">
            {violations.map((violation, index) => (
              <li
                className="rounded-md border px-3 py-2"
                key={`${violation.employee_id}-${violation.check}-${index}`}
              >
                {violation.employee_no} {violation.employee_name ?? ""} ·{" "}
                {violation.check}：应为 {violation.expected}，实际{" "}
                {violation.actual}
              </li>
            ))}
          </ul>
        </section>
      )}

      {formulaErrors.length > 0 && (
        <section data-testid={`${testId}-formula-errors`}>
          <h3 className="mb-1 font-semibold">
            公式错误（{formulaErrorCount ?? formulaErrors.length}）
          </h3>
          <ul className="space-y-1">
            {formulaErrors.map((error, index) => (
              <li
                className="rounded-md border px-3 py-2"
                key={`${error.code}-${error.field_key ?? "field"}-${index}`}
              >
                {error.message}
                {error.field_key ? `（${error.field_key}）` : ""}
              </li>
            ))}
          </ul>
        </section>
      )}

      {blockers.length > 0 && (
        <section data-testid={`${testId}-blockers`}>
          <h3 className="mb-1 font-semibold">
            阻塞项（{blockerCount ?? blockers.length}）
          </h3>
          <ul className="flex flex-wrap gap-1">
            {blockers.map((blocker) => (
              <li
                className="rounded border bg-muted/30 px-2 py-0.5 text-xs"
                key={`${blocker.type}-${blocker.id}`}
              >
                {blocker.label}
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  )
}
