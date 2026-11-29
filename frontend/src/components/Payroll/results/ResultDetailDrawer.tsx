import type { PayrollResultFieldPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { formatDateTimeShanghai } from "@/lib/datetime"
import {
  PAYROLL_ATTENDANCE_FIELD_KEYS,
  PAYROLL_ATTENDANCE_FIELD_LABELS,
  PAYROLL_CALC_RUN_STATUS_LABELS,
  PAYROLL_CALC_RUN_TRIGGER_LABELS,
  PAYROLL_RESULT_SOURCE_LABELS,
  SALARY_FIELD_CATEGORY_LABELS,
  SALARY_FIELD_CATEGORY_ORDER,
} from "@/lib/payroll-enums"
import { ErrorState, LoadingState } from "../shared/StateViews"
import { PayrollMonthStatusBadge } from "../shared/StatusBadge"
import { usePayrollResultDetail } from "./queries"
import { formatPayrollValue } from "./result-format"

interface ResultDetailDrawerProps {
  companyId: string
  month: string
  employeeId: string | null
  onClose: () => void
}

function sourceVariant(source: PayrollResultFieldPublic["source"]) {
  if (source === "formula") return "default" as const
  if (source === "plan") return "secondary" as const
  return "outline" as const
}

function FieldDetail({ field }: { field: PayrollResultFieldPublic }) {
  return (
    <div
      className="rounded-md border px-3 py-2"
      data-testid={`detail-field-${field.field_key}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <span className="font-medium">{field.label}</span>
          <span className="ml-2 font-mono text-xs text-muted-foreground">
            {field.field_key}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant={sourceVariant(field.source)}>
            {PAYROLL_RESULT_SOURCE_LABELS[field.source]}
          </Badge>
          <span className="min-w-[96px] text-right font-mono tabular-nums">
            {formatPayrollValue(field.value, field.format)}
          </span>
        </div>
      </div>
      <div className="mt-2 space-y-1 text-xs text-muted-foreground">
        {field.formula && (
          <div className="break-all">
            公式：<code className="text-foreground">{field.formula}</code>
          </div>
        )}
        {field.composition && (
          <div>
            薪资构成 v{field.composition.version_no} ·{" "}
            {field.composition.comp_name} · 来源列{" "}
            <code>{field.composition.source_label}</code> ={" "}
            {field.composition.amount}
          </div>
        )}
        {field.calc_mode === "fixed" && field.fixed_value != null && (
          <div>固定值：{field.fixed_value}</div>
        )}
        {field.calc_mode === "import" && field.source_key && (
          <div>
            取数来源：
            {PAYROLL_ATTENDANCE_FIELD_KEYS.includes(
              field.source_key as (typeof PAYROLL_ATTENDANCE_FIELD_KEYS)[number],
            )
              ? "考勤月汇总"
              : "月度输入"}
            {" · "}
            <code>{field.source_key}</code>
          </div>
        )}
        {field.dependencies.length > 0 && (
          <div className="flex flex-wrap gap-1">
            <span>依赖：</span>
            {field.dependencies.map((dependency) => (
              <span
                key={dependency.key}
                className="rounded bg-muted px-1.5 py-0.5 text-foreground"
              >
                {dependency.label} = {dependency.value || "—"}
              </span>
            ))}
          </div>
        )}
        {field.parameters.length > 0 && (
          <div className="flex flex-wrap gap-1">
            <span>参数：</span>
            {field.parameters.map((parameter) => (
              <span
                key={parameter.key}
                className="rounded bg-muted px-1.5 py-0.5 text-foreground"
              >
                {parameter.label} = {parameter.value || "—"}
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

/**
 * The detail drawer explains every number: field sources and formulas,
 * one-level dependencies and parameters, the attendance source, the producing
 * run, the five consistency checks, and the run's warnings.
 */
export function ResultDetailDrawer({
  companyId,
  month,
  employeeId,
  onClose,
}: ResultDetailDrawerProps) {
  const query = usePayrollResultDetail(companyId, month, employeeId)
  const detail = query.data

  return (
    <Sheet
      open={employeeId !== null}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <SheetContent
        className="flex w-full flex-col gap-0 overflow-y-auto sm:max-w-5xl"
        data-testid="result-detail-drawer"
      >
        <SheetHeader>
          <SheetTitle>
            {detail
              ? `${detail.employee.employee_name} · ${detail.employee.employee_no}`
              : "薪资结果"}
          </SheetTitle>
          <SheetDescription>
            {detail
              ? `${detail.attribution.dept_name} · ${detail.attribution.position_name} · ${
                  detail.attribution.cost_org_name ?? "未分配成本中心"
                }`
              : "字段来源、公式、考勤来源、核算批次与一致性校验"}
          </SheetDescription>
        </SheetHeader>
        <div className="flex flex-col gap-4 px-4 pb-6">
          {query.isLoading ? (
            <LoadingState rows={4} />
          ) : query.isError || !detail ? (
            <ErrorState
              onRetry={() => {
                void query.refetch()
              }}
            />
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <PayrollMonthStatusBadge status={detail.month_status} />
                <Badge variant="outline">
                  {detail.data_source === "snapshot"
                    ? `已发快照 v${detail.snapshot_version ?? "?"}`
                    : "当前成功核算结果"}
                </Badge>
              </div>

              {detail.warnings && detail.warnings.length > 0 && (
                <div
                  className="space-y-1 rounded-md border border-amber-500/40 bg-amber-500/5 px-3 py-2 text-sm"
                  data-testid="detail-warnings"
                >
                  {detail.warnings.map((warning) => (
                    <div key={`${warning.code}-${warning.message}`}>
                      {warning.message}
                    </div>
                  ))}
                </div>
              )}

              <div
                className="grid grid-cols-2 gap-3 rounded-md border bg-card p-3 sm:grid-cols-4"
                data-testid="detail-kpis"
              >
                {[
                  ["应发工资", "gross"],
                  ["本期社保", "social_this"],
                  ["本期个税", "tax"],
                  ["实发工资", "net"],
                ].map(([label, key]) => {
                  const field = (detail.fields ?? []).find(
                    (item) => item.field_key === key,
                  )
                  return (
                    <div key={key} data-testid={`detail-kpi-${key}`}>
                      <div className="text-xs text-muted-foreground">
                        {label}
                      </div>
                      <div className="font-mono text-lg font-semibold tabular-nums">
                        {field
                          ? formatPayrollValue(field.value, field.format)
                          : "—"}
                      </div>
                    </div>
                  )
                })}
              </div>

              {SALARY_FIELD_CATEGORY_ORDER.map((category) => {
                const fields = (detail.fields ?? []).filter(
                  (field) => field.category === category,
                )
                if (fields.length === 0) return null
                return (
                  <section key={category} className="space-y-2">
                    <h3 className="text-sm font-semibold">
                      {SALARY_FIELD_CATEGORY_LABELS[category]}
                    </h3>
                    {fields.map((field) => (
                      <FieldDetail key={field.field_key} field={field} />
                    ))}
                  </section>
                )
              })}

              <section className="space-y-2" data-testid="detail-attendance">
                <h3 className="text-sm font-semibold">考勤来源（只读）</h3>
                <div className="grid gap-x-6 gap-y-1 rounded-md border bg-card p-3 text-xs sm:grid-cols-3">
                  <div>
                    考勤月：{" "}
                    {detail.attendance_source.attendance_month_id ?? "—"}
                  </div>
                  <div>
                    锁定快照：v
                    {detail.attendance_source.attendance_snapshot_version ??
                      "—"}
                  </div>
                  <div>
                    锁定时间：
                    {formatDateTimeShanghai(detail.attendance_source.locked_at)}
                  </div>
                  <div>
                    考勤批次：
                    {detail.attendance_source.attendance_calc_run_id ?? "—"}
                  </div>
                  <div>
                    计算版本：{detail.attendance_source.calc_version ?? "—"}
                  </div>
                  <div>
                    规则版本：{detail.attendance_source.rules_version ?? "—"}
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-x-4 gap-y-1 rounded-md border bg-card p-3 text-sm sm:grid-cols-3">
                  {PAYROLL_ATTENDANCE_FIELD_KEYS.map((key) => (
                    <div key={key} className="flex justify-between gap-2">
                      <span className="text-muted-foreground">
                        {PAYROLL_ATTENDANCE_FIELD_LABELS[key]}
                      </span>
                      <span className="font-mono tabular-nums">
                        {detail.attendance_source.values?.[key] ?? "—"}
                      </span>
                    </div>
                  ))}
                </div>
              </section>

              <section className="space-y-2" data-testid="detail-run">
                <h3 className="text-sm font-semibold">核算批次</h3>
                <div className="grid gap-x-6 gap-y-1 rounded-md border bg-card p-3 text-sm sm:grid-cols-2">
                  <div>
                    批次：
                    <span className="font-mono text-xs">{detail.run.id}</span>
                  </div>
                  <div>
                    触发：{PAYROLL_CALC_RUN_TRIGGER_LABELS[detail.run.trigger]}{" "}
                    · {PAYROLL_CALC_RUN_STATUS_LABELS[detail.run.status]}
                  </div>
                  <div>
                    完成时间：
                    {formatDateTimeShanghai(detail.run.finished_at)}
                  </div>
                  <div>操作人：{detail.run.triggered_by_name ?? "—"}</div>
                  <div>配置快照版本：v{detail.run.config_snapshot_version}</div>
                  <div>输入版本：v{detail.run.input_version}</div>
                </div>
              </section>

              <section className="space-y-2" data-testid="detail-consistency">
                <h3 className="text-sm font-semibold">一致性校验</h3>
                <div className="divide-y rounded-md border bg-card">
                  {(detail.consistency ?? []).map((check) => (
                    <div
                      key={check.check}
                      className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
                    >
                      <span>{check.label}</span>
                      <span className="flex items-center gap-3">
                        <span className="text-xs text-muted-foreground">
                          期望 {check.expected} / 实际 {check.actual}
                        </span>
                        <Badge
                          variant={
                            check.status === "pass"
                              ? "secondary"
                              : "destructive"
                          }
                        >
                          {check.status === "pass" ? "通过" : "不通过"}
                        </Badge>
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}
