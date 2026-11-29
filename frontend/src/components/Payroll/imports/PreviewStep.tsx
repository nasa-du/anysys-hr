import type { FieldDefPublic, PayrollImportPreviewPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import {
  PAYROLL_ATTENDANCE_LOCK_LABELS,
  PAYROLL_IMPORT_ROW_STATUS_LABELS,
  type PayrollImportRowStatus,
} from "@/lib/payroll-enums"
import { importableFields } from "./MappingStep"

const BLOCK_REASON_LABELS: Record<string, string> = {
  month_confirmed: "薪资月份已确认，不能提交导入",
  month_paid: "薪资月份已发放，不能提交导入",
  no_valid_records: "没有有效记录，无法提交",
  preview_expired: "预览已过期，请重新上传或粘贴",
  import_commit_conflict: "批次状态已变化，请刷新后重试",
}

const COVERAGE_LABELS: Record<string, string> = {
  missing: "考勤月不存在",
  unlocked: `考勤月${PAYROLL_ATTENDANCE_LOCK_LABELS.unlocked}`,
  locked: `考勤月${PAYROLL_ATTENDANCE_LOCK_LABELS.locked}`,
}

function sampleStatusVariant(status: PayrollImportRowStatus) {
  if (status === "error") return "destructive" as const
  return "secondary" as const
}

function EmployeeChips({
  employees,
  total,
  empty,
}: {
  employees: Array<{ employee_no: string; employee_name: string }>
  total: number
  empty: string
}) {
  if (total === 0) {
    return <p className="text-sm text-muted-foreground">{empty}</p>
  }
  return (
    <div className="flex flex-wrap gap-1.5">
      {employees.map((employee) => (
        <Badge key={employee.employee_no} variant="outline">
          {employee.employee_no} {employee.employee_name}
        </Badge>
      ))}
      {total > employees.length && (
        <Badge variant="secondary">另有 {total - employees.length} 人</Badge>
      )}
    </div>
  )
}

interface PreviewStepProps {
  preview: PayrollImportPreviewPublic
  fields: FieldDefPublic[]
}

export function PreviewStep({ preview, fields }: PreviewStepProps) {
  const labels = new Map(fields.map((field) => [field.field_key, field.label]))
  const presentFields = importableFields(fields)
    .map((field) => field.field_key)
    .filter((key) => key in (preview.batch.column_mapping ?? {}))
  const ignored = preview.ignored_columns
  const issues = [...preview.errors, ...preview.warnings]
  const manualOverwrites = new Set(
    preview.impact.manual_overwrites.values.map(
      (item) => `${item.employee_id}:${item.field_key}`,
    ),
  )
  const hasAttendance = preview.samples.some(
    (sample) => sample.attendance_values != null,
  )
  return (
    <div className="space-y-5" data-testid="import-preview-step">
      <div className="flex flex-wrap gap-2">
        <Badge variant="secondary">文件 {preview.stats.source_rows} 行</Badge>
        <Badge variant="default">有效 {preview.stats.valid_records} 行</Badge>
        <Badge variant="destructive">错误 {preview.stats.error_records}</Badge>
        <Badge variant="outline">警告 {preview.warning_total} 条</Badge>
        {preview.impact.manual_overwrites.count > 0 && (
          <Badge variant="outline">
            覆盖手工值 {preview.impact.manual_overwrites.count} 项
          </Badge>
        )}
      </div>

      <div
        className={`rounded-md border px-3 py-2 text-sm ${
          preview.can_commit
            ? "border-emerald-500/40 bg-emerald-500/5"
            : "border-destructive/40 bg-destructive/5 text-destructive"
        }`}
        data-testid="import-can-commit"
      >
        {preview.can_commit
          ? "校验通过，可以提交。提交只更新月度输入，不会自动核算。"
          : `不能提交：${
              preview.commit_blocked_reason
                ? (BLOCK_REASON_LABELS[preview.commit_blocked_reason] ??
                  preview.commit_blocked_reason)
                : "存在未解决的问题"
            }`}
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <ImportImpactCard preview={preview} />
        <section className="rounded-md border p-4">
          <h3 className="mb-2 text-sm font-semibold">考勤对齐</h3>
          <p className="text-sm">
            {COVERAGE_LABELS[preview.attendance_coverage.status] ?? "未知"}
            {preview.attendance_coverage.summary_count > 0 &&
              ` · 汇总 ${preview.attendance_coverage.summary_count} 人`}
          </p>
          <div className="mt-3 space-y-3 text-sm">
            <div>
              <div className="mb-1 text-muted-foreground">
                汇总缺少的在册员工
              </div>
              <EmployeeChips
                employees={preview.attendance_coverage.missing.employees.map(
                  (employee) => ({
                    employee_no: employee.employee_no,
                    employee_name: employee.employee_name,
                  }),
                )}
                total={preview.attendance_coverage.missing.count}
                empty="无"
              />
            </div>
            <div>
              <div className="mb-1 text-muted-foreground">
                汇总中的范围外员工
              </div>
              <EmployeeChips
                employees={preview.attendance_coverage.extra.employees.map(
                  (employee) => ({
                    employee_no: employee.employee_no,
                    employee_name: employee.employee_name,
                  }),
                )}
                total={preview.attendance_coverage.extra.count}
                empty="无"
              />
            </div>
            {preview.attendance_coverage.inconsistent.count > 0 && (
              <div>
                <div className="mb-1 text-muted-foreground">快照不一致</div>
                <EmployeeChips
                  employees={preview.attendance_coverage.inconsistent.employees.map(
                    (employee) => ({
                      employee_no: employee.employee_no,
                      employee_name: employee.employee_name,
                    }),
                  )}
                  total={preview.attendance_coverage.inconsistent.count}
                  empty="无"
                />
              </div>
            )}
          </div>
        </section>
      </div>

      {ignored.length > 0 && (
        <section
          className="rounded-md border p-4"
          data-testid="ignored-columns"
        >
          <h3 className="mb-2 text-sm font-semibold">已忽略列</h3>
          <div className="flex flex-wrap gap-1.5">
            {ignored.map((column) => (
              <Badge key={column.column} variant="outline">
                {column.column} ·{" "}
                {column.kind === "attendance"
                  ? "考勤列"
                  : column.kind === "non_importable"
                    ? "非导入列"
                    : "未知列"}
              </Badge>
            ))}
          </div>
        </section>
      )}

      <SourceLegend hasAttendance={hasAttendance} />

      <section className="space-y-2" data-testid="import-samples">
        <h3 className="text-sm font-semibold">标准化样例（前 20 行）</h3>
        <div className="overflow-x-auto rounded-md border">
          <table className="w-full min-w-[720px] text-sm">
            <thead>
              <tr className="border-b bg-muted/40 text-left">
                <th className="px-2 py-2">行</th>
                <th className="px-2 py-2">工号</th>
                <th className="px-2 py-2">姓名</th>
                {presentFields.map((key) => (
                  <th key={key} className="px-2 py-2 text-right">
                    {labels.get(key) ?? key}
                  </th>
                ))}
                {hasAttendance && (
                  <>
                    <th className="bg-sky-500/10 px-2 py-2 text-right">
                      出勤(工作)
                    </th>
                    <th className="bg-sky-500/10 px-2 py-2 text-right">
                      出勤(周末)
                    </th>
                  </>
                )}
                <th className="px-2 py-2">状态</th>
              </tr>
            </thead>
            <tbody>
              {preview.samples.map((sample) => (
                <tr
                  key={sample.source_row_number}
                  data-source={sample.status === "error" ? "error" : "file"}
                  className={`border-b last:border-0 ${
                    sample.status === "error" ? "bg-destructive/5" : ""
                  }`}
                >
                  <td className="px-2 py-2 font-mono text-xs">
                    {sample.source_row_number}
                  </td>
                  <td className="px-2 py-2">{sample.employee_no ?? "—"}</td>
                  <td className="px-2 py-2">{sample.employee_name ?? "—"}</td>
                  {presentFields.map((key) => {
                    const manual =
                      sample.employee_id != null &&
                      manualOverwrites.has(`${sample.employee_id}:${key}`)
                    const source =
                      sample.status === "error"
                        ? "error"
                        : manual
                          ? "manual"
                          : "file"
                    return (
                      <td
                        key={key}
                        data-source={source}
                        className={`px-2 py-2 text-right font-mono ${
                          manual ? "bg-amber-500/10" : ""
                        }`}
                      >
                        {sample.values[key] ?? "—"}
                      </td>
                    )
                  })}
                  {hasAttendance && (
                    <>
                      <td
                        className="bg-sky-500/10 px-2 py-2 text-right font-mono"
                        data-source="attendance"
                      >
                        {sample.attendance_values?.weekday_attended ?? "—"}
                      </td>
                      <td
                        className="bg-sky-500/10 px-2 py-2 text-right font-mono"
                        data-source="attendance"
                      >
                        {sample.attendance_values?.weekend_attended ?? "—"}
                      </td>
                    </>
                  )}
                  <td className="px-2 py-2">
                    <Badge variant={sampleStatusVariant(sample.status)}>
                      {PAYROLL_IMPORT_ROW_STATUS_LABELS[sample.status]}
                    </Badge>
                    {sample.error_message && (
                      <div className="mt-1 text-xs text-destructive">
                        {sample.error_message}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {preview.impact.missing.count > 0 && (
        <section className="space-y-2" data-testid="zeroed-samples">
          <h3 className="text-sm font-semibold">
            文件中缺失的在册员工
            <span className="ml-1 font-normal text-muted-foreground">
              （出现的 {presentFields.length} 个列将按 0 写入）
            </span>
          </h3>
          <div className="overflow-x-auto rounded-md border">
            <table className="w-full min-w-[560px] text-sm">
              <thead>
                <tr className="border-b bg-muted/40 text-left">
                  <th className="px-2 py-2">工号</th>
                  <th className="px-2 py-2">姓名</th>
                  {presentFields.map((key) => (
                    <th key={key} className="px-2 py-2 text-right">
                      {labels.get(key) ?? key}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {preview.impact.missing.employees
                  .slice(0, 20)
                  .map((employee) => (
                    <tr
                      key={employee.employee_id}
                      data-source="zeroed"
                      className="border-b bg-muted/20 last:border-0"
                    >
                      <td className="px-2 py-2 font-mono text-xs">
                        {employee.employee_no}
                      </td>
                      <td className="px-2 py-2">{employee.employee_name}</td>
                      {presentFields.map((key) => (
                        <td
                          key={key}
                          className="px-2 py-2 text-right font-mono text-muted-foreground"
                          data-source="zeroed"
                        >
                          0.00
                        </td>
                      ))}
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
          {preview.impact.missing.count > 20 && (
            <p className="text-xs text-muted-foreground">
              另有 {preview.impact.missing.count - 20} 人未展示。
            </p>
          )}
        </section>
      )}

      {issues.length > 0 && (
        <section className="space-y-2" data-testid="import-issues">
          <h3 className="text-sm font-semibold">
            错误与警告{" "}
            <span className="font-normal text-muted-foreground">
              （{preview.error_total} 个错误 / {preview.warning_total} 个警告）
            </span>
          </h3>
          <div className="max-h-64 space-y-1 overflow-y-auto rounded-md border p-2 text-sm">
            {issues.map((issue, index) => (
              <div
                key={`${issue.code}-${issue.source_row_number}-${index}`}
                className={`flex flex-wrap items-center gap-2 rounded px-2 py-1 ${
                  issue.severity === "error"
                    ? "bg-destructive/5"
                    : "bg-amber-500/5"
                }`}
              >
                <Badge
                  variant={
                    issue.severity === "error" ? "destructive" : "outline"
                  }
                >
                  {issue.severity === "error" ? "错误" : "警告"}
                </Badge>
                {issue.source_row_number != null && (
                  <span className="text-muted-foreground">
                    第 {issue.source_row_number} 行
                  </span>
                )}
                {issue.employee_no && (
                  <span className="font-mono text-xs">{issue.employee_no}</span>
                )}
                <code className="text-xs">{issue.code}</code>
                <span>{issue.message}</span>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}

function SourceLegend({ hasAttendance }: { hasAttendance: boolean }) {
  return (
    <div
      className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground"
      data-testid="import-source-legend"
    >
      {hasAttendance && (
        <span className="flex items-center gap-1.5">
          <i className="size-2.5 rounded-sm bg-sky-500/60" />
          考勤拉取（只读）
        </span>
      )}
      <span className="flex items-center gap-1.5">
        <i className="size-2.5 rounded-sm bg-muted-foreground/30" />
        文件写入
      </span>
      <span className="flex items-center gap-1.5">
        <i className="size-2.5 rounded-sm bg-amber-500/60" />
        覆盖手工值
      </span>
      <span className="flex items-center gap-1.5">
        <i className="size-2.5 rounded-sm bg-muted-foreground/20" />
        缺失将清零
      </span>
      <span className="flex items-center gap-1.5">
        <i className="size-2.5 rounded-sm bg-destructive/60" />
        错误行
      </span>
    </div>
  )
}

function ImportImpactCard({
  preview,
}: {
  preview: PayrollImportPreviewPublic
}) {
  const impact = preview.impact
  const manual = impact.manual_overwrites
  return (
    <section className="rounded-md border p-4" data-testid="import-impact">
      <h3 className="mb-2 text-sm font-semibold">覆盖影响</h3>
      <div className="grid grid-cols-2 gap-3 text-sm">
        <div>
          <div className="text-muted-foreground">新增员工</div>
          <div className="font-medium">{impact.added.count}</div>
        </div>
        <div>
          <div className="text-muted-foreground">将被清零的缺失员工</div>
          <div className="font-medium">{impact.zeroed.count}</div>
        </div>
        <div>
          <div className="text-muted-foreground">值发生变化</div>
          <div className="font-medium">{impact.changed.count}</div>
        </div>
        <div>
          <div className="text-muted-foreground">文件中缺失</div>
          <div className="font-medium">{impact.missing.count}</div>
        </div>
      </div>
      {impact.missing.count > 0 && (
        <div className="mt-3">
          <div className="mb-1 text-xs text-muted-foreground">
            文件中缺失的在册员工（出现列按 0 写入）
          </div>
          <EmployeeChips
            employees={impact.missing.employees}
            total={impact.missing.count}
            empty="无"
          />
        </div>
      )}
      {manual.count > 0 && (
        <div className="mt-3 space-y-1">
          <div className="text-xs text-muted-foreground">将覆盖的手工值</div>
          {manual.values.map((item) => (
            <div
              key={`${item.employee_no}-${item.field_key}`}
              className="flex flex-wrap items-center gap-1 text-xs"
            >
              <span className="font-mono">{item.employee_no}</span>
              <span>{item.field_label}</span>
              <span className="text-muted-foreground line-through">
                {item.old_value}
              </span>
              <span>→</span>
              <span className="font-medium">{item.new_value}</span>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
