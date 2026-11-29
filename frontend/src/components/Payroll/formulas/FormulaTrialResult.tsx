import { AlertTriangle, CheckCircle2, FlaskConical } from "lucide-react"

import type { FormulaTrialPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { PAYROLL_RESULT_SOURCE_LABELS } from "@/lib/payroll-enums"

interface FormulaTrialResultProps {
  trial: FormulaTrialPublic | undefined
  isLoading: boolean
  errorMessage?: string | null
}

function sourceLabel(source: string): string {
  return (
    PAYROLL_RESULT_SOURCE_LABELS[
      source as keyof typeof PAYROLL_RESULT_SOURCE_LABELS
    ] ?? source
  )
}

/** Live synthetic or employee trial output from ``POST /formulas/trial``. */
export function FormulaTrialResult({
  trial,
  isLoading,
  errorMessage,
}: FormulaTrialResultProps) {
  if (isLoading) {
    return (
      <p
        className="text-sm text-muted-foreground"
        data-testid="formula-trial-loading"
      >
        正在试算…
      </p>
    )
  }
  if (errorMessage) {
    return (
      <p className="text-sm text-destructive" data-testid="formula-trial-error">
        {errorMessage}
      </p>
    )
  }
  if (!trial) {
    return (
      <p
        className="text-sm text-muted-foreground"
        data-testid="formula-trial-empty"
      >
        输入公式后将使用合成样例实时试算。
      </p>
    )
  }

  const trialFields = trial.fields ?? []
  const formulaErrors = trial.formula_errors ?? []
  const visibleFields = trialFields.filter(
    (field) => field.value !== null || field.formula !== null,
  )
  const hasErrors = formulaErrors.length > 0
  const violations = trial.violations ?? []
  const warnings = trial.warnings ?? []

  return (
    <div className="space-y-3" data-testid="formula-trial-result">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="outline" className="gap-1">
          <FlaskConical className="size-3" />
          {trial.mode === "synthetic"
            ? `合成样例：${trial.sample_label ?? ""}`
            : "员工试算"}
        </Badge>
        <span className="text-xs text-muted-foreground">
          引擎版本 {trial.engine_version}
        </span>
      </div>

      {hasErrors ? (
        <div
          className="space-y-1 rounded-md border border-destructive/40 bg-destructive/5 p-3"
          data-testid="formula-trial-errors"
        >
          {formulaErrors.map((error, index) => (
            <div
              key={`${error.code}-${error.field_key ?? ""}-${index}`}
              className="flex items-start gap-2 text-sm text-destructive"
            >
              <AlertTriangle className="mt-0.5 size-4 shrink-0" />
              <span>
                <code className="text-xs">{error.code}</code>
                {" · "}
                {error.message}
                {error.position !== null && error.position !== undefined
                  ? `（位置 ${error.position}）`
                  : ""}
              </span>
            </div>
          ))}
        </div>
      ) : (
        <div className="flex items-center gap-2 text-sm text-emerald-700">
          <CheckCircle2 className="size-4" />
          公式编译通过
        </div>
      )}

      {visibleFields.length > 0 && (
        <div className="max-h-64 overflow-auto rounded-md border">
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-muted/60 text-left">
              <tr>
                <th className="px-2 py-1 font-medium">字段</th>
                <th className="px-2 py-1 font-medium">数值</th>
                <th className="px-2 py-1 font-medium">来源</th>
              </tr>
            </thead>
            <tbody>
              {visibleFields.map((field) => (
                <tr
                  key={field.field_key}
                  className="border-t"
                  data-testid={`formula-trial-field-${field.field_key}`}
                >
                  <td className="px-2 py-1">
                    <span className="font-medium">{field.label}</span>
                    <code className="ml-1 text-[10px] text-muted-foreground">
                      {field.field_key}
                    </code>
                  </td>
                  <td className="px-2 py-1 font-mono tabular-nums">
                    {field.value ?? "—"}
                  </td>
                  <td className="px-2 py-1">{sourceLabel(field.source)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {violations.length > 0 && (
        <div
          className="rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900"
          data-testid="formula-trial-violations"
        >
          {violations.map((violation) => (
            <p key={violation.check}>
              一致性检查 {violation.check}：期望 {violation.expected}，实际{" "}
              {violation.actual}
            </p>
          ))}
        </div>
      )}

      {warnings.length > 0 && (
        <div className="space-y-1 text-xs text-amber-800">
          {warnings.map((warning) => (
            <p key={`${warning.code}-${warning.field_key ?? ""}`}>
              {warning.message}
            </p>
          ))}
        </div>
      )}
    </div>
  )
}
