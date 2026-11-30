import { Download, RefreshCw } from "lucide-react"

import type { DepartmentSummaryPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { useCompany } from "@/contexts/CompanyContext"
import { usePayrollMonth } from "@/contexts/PayrollMonthContext"
import { formatDateTimeShanghai } from "@/lib/datetime"
import { PAYROLL_MONTH_STATUS_LABELS } from "@/lib/payroll-enums"
import { formatMoney } from "../shared/number-format"
import { PayrollStaleBadgeView } from "../shared/StaleBadge"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import { PayrollMonthStatusBadge } from "../shared/StatusBadge"
import {
  useDepartmentSummary,
  useExportDepartmentSummary,
} from "./exports-queries"

function dataSourceLabel(summary: DepartmentSummaryPublic): string {
  if (summary.data_source === "snapshot") {
    return `已发快照 v${summary.snapshot_version ?? "?"}`
  }
  if (summary.data_source === "current") {
    return "当前成功核算批次"
  }
  return "无成功核算结果"
}

/**
 * 部门汇总: the frozen department-path tree with inclusive roll-up and the
 * company total. Paid months read the latest paid snapshot; other months read
 * the current successful run. The Excel export includes an explanation sheet.
 */
export function DepartmentSummaryPanel({ companyId }: { companyId: string }) {
  const { month } = usePayrollMonth()
  const { selectedCompany } = useCompany()
  const query = useDepartmentSummary(companyId, month)
  const exportWorkbook = useExportDepartmentSummary(companyId, month)

  if (query.isLoading) return <LoadingState rows={5} />
  if (query.isError || !query.data) {
    return (
      <ErrorState
        onRetry={() => {
          void query.refetch()
        }}
      />
    )
  }

  const summary = query.data
  const empty = summary.data.length === 0

  return (
    <div className="space-y-4" data-testid="department-summary-panel">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <PayrollMonthStatusBadge status={summary.status} />
          {summary.needs_recalc && (
            <PayrollStaleBadgeView badge="needs_recalc" />
          )}
          <Badge variant="outline" data-testid="department-summary-source">
            {dataSourceLabel(summary)}
          </Badge>
          <span className="text-muted-foreground">
            生成时间 {formatDateTimeShanghai(summary.generated_at)}
          </span>
        </div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          data-testid="department-summary-export"
          disabled={exportWorkbook.isPending}
          onClick={() => exportWorkbook.mutate()}
        >
          <Download className="mr-1 size-4" />
          {exportWorkbook.isPending ? "导出中…" : "导出 Excel"}
        </Button>
      </div>

      {exportWorkbook.isError && (
        <p className="text-sm text-destructive" role="alert">
          {exportWorkbook.error instanceof Error
            ? exportWorkbook.error.message
            : "导出失败，请重试"}
        </p>
      )}

      {empty ? (
        <EmptyState
          title="该月份暂无成功核算结果"
          message={`当前月份状态为「${
            PAYROLL_MONTH_STATUS_LABELS[summary.status]
          }」。完成核算后，这里会按核算时冻结的部门路径汇总。`}
          action={
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                void query.refetch()
              }}
            >
              <RefreshCw className="mr-1 size-4" />
              刷新
            </Button>
          }
        />
      ) : (
        <>
          <p className="text-sm text-muted-foreground">
            {summary.company_name} ·
            按核算时冻结的部门路径汇总，父级包含全部下级。
          </p>
          <Table data-testid="department-summary-table">
            <TableHeader>
              <TableRow>
                <TableHead>部门</TableHead>
                <TableHead className="text-right">人数</TableHead>
                <TableHead className="text-right">应发工资</TableHead>
                <TableHead className="text-right">本期社保</TableHead>
                <TableHead className="text-right">本期个税</TableHead>
                <TableHead className="text-right">预支工资</TableHead>
                <TableHead className="text-right">实发工资</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {summary.data.map((row) => (
                <TableRow
                  key={row.dept_id}
                  data-testid={`department-summary-row-${row.dept_code}`}
                >
                  <TableCell>
                    <span
                      style={{ paddingLeft: `${(row.level - 1) * 20}px` }}
                      className="inline-block"
                    >
                      {row.dept_code} {row.dept_name}
                    </span>
                  </TableCell>
                  <TableCell className="text-right">{row.headcount}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatMoney(row.gross)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatMoney(row.social_this)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatMoney(row.tax)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatMoney(row.paid_advance)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatMoney(row.net)}
                  </TableCell>
                </TableRow>
              ))}
              <TableRow
                className="bg-muted/40 font-semibold"
                data-testid="department-summary-total"
              >
                <TableCell>
                  公司合计
                  {selectedCompany ? ` · ${selectedCompany.company_name}` : ""}
                </TableCell>
                <TableCell className="text-right">
                  {summary.totals.headcount}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatMoney(summary.totals.gross)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatMoney(summary.totals.social_this)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatMoney(summary.totals.tax)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatMoney(summary.totals.paid_advance)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatMoney(summary.totals.net)}
                </TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </>
      )}
    </div>
  )
}
