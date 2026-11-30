import { formatPayrollValue } from "../results/result-format"
import {
  buildPayslipGroups,
  buildPayslipSummary,
  type PayslipSource,
} from "./payslip-format"

interface PayslipDocumentProps {
  source: PayslipSource
  month: string
  companyName: string
}

/**
 * Read-only payslip table: header identity, category groups with the three
 * subtotals, and the fixed four-cell summary. No calculation happens here.
 */
export function PayslipDocument({
  source,
  month,
  companyName,
}: PayslipDocumentProps) {
  const groups = buildPayslipGroups(source.fields, source.totals)
  // Summary cells are ordinary field values: social_this and tax are
  // deduction fields, so the total-category map alone would show zero.
  const values = Object.fromEntries(
    source.fields.map((field) => [field.fieldKey, field.value]),
  )
  const summary = buildPayslipSummary(values)

  return (
    <article
      className="rounded-lg border bg-card p-5 shadow-sm sm:p-8"
      data-testid="payslip-document"
    >
      <header className="flex flex-wrap items-end justify-between gap-3 border-b-2 border-foreground/80 pb-3">
        <div className="text-base font-semibold" data-testid="payslip-company">
          {source.companyName || companyName}
        </div>
        <h2 className="text-2xl font-bold tracking-[0.3em]">工资条</h2>
        <div className="text-lg font-semibold" data-testid="payslip-period">
          {month}
        </div>
      </header>

      <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-4">
        <div>
          <dt className="inline text-muted-foreground">姓名：</dt>
          <dd className="inline" data-testid="payslip-employee-name">
            {source.employeeName}
          </dd>
        </div>
        <div>
          <dt className="inline text-muted-foreground">工号：</dt>
          <dd className="inline" data-testid="payslip-employee-no">
            {source.employeeNo}
          </dd>
        </div>
        <div>
          <dt className="inline text-muted-foreground">部门：</dt>
          <dd className="inline" data-testid="payslip-dept">
            {source.deptName}
          </dd>
        </div>
        <div>
          <dt className="inline text-muted-foreground">岗位：</dt>
          <dd className="inline" data-testid="payslip-position">
            {source.positionName}
          </dd>
        </div>
      </dl>

      <div className="mt-4 space-y-3">
        {groups.map((group) => (
          <section
            key={group.category}
            data-testid={`payslip-group-${group.category}`}
          >
            <h3 className="border-l-4 border-foreground/70 bg-muted px-2 py-1 text-sm font-semibold">
              {group.label}
            </h3>
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="text-muted-foreground">
                  <th className="border-b px-2 py-1 text-left font-normal">
                    项目
                  </th>
                  <th className="border-b px-2 py-1 text-right font-normal">
                    数值
                  </th>
                </tr>
              </thead>
              <tbody>
                {group.fields.map((field) => (
                  <tr
                    key={field.fieldKey}
                    className="border-b border-muted"
                    data-testid={`payslip-field-${field.fieldKey}`}
                  >
                    <td className="px-2 py-1">{field.label}</td>
                    <td className="px-2 py-1 text-right tabular-nums">
                      {formatPayrollValue(field.value, field.format)}
                    </td>
                  </tr>
                ))}
                {group.subtotalLabel !== null && (
                  <tr
                    className="border-y bg-muted/40 font-semibold"
                    data-testid={`payslip-subtotal-${group.category}`}
                  >
                    <td className="px-2 py-1">{group.subtotalLabel}</td>
                    <td className="px-2 py-1 text-right tabular-nums">
                      {formatPayrollValue(group.subtotalValue, "money")}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </section>
        ))}
      </div>

      <section
        className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4"
        data-testid="payslip-summary"
      >
        {summary.map((cell) => (
          <div
            key={cell.fieldKey}
            className="rounded-md border bg-muted/30 px-3 py-2"
            data-testid={`payslip-summary-${cell.fieldKey}`}
          >
            <div className="text-xs text-muted-foreground">{cell.label}</div>
            <div className="mt-1 text-right text-lg font-bold tabular-nums">
              {formatPayrollValue(cell.value, "money")}
            </div>
          </div>
        ))}
      </section>
    </article>
  )
}
