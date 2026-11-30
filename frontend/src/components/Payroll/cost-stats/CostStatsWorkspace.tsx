import { Link } from "@tanstack/react-router"
import { RefreshCw } from "lucide-react"
import { useState } from "react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableRow } from "@/components/ui/table"
import { usePayrollMonth } from "@/contexts/PayrollMonthContext"
import { formatDateTimeShanghai } from "@/lib/datetime"
import { PAYROLL_MONTH_STATUS_LABELS } from "@/lib/payroll-enums"
import { payrollDataSourceLabel } from "../shared/data-source"
import { PayrollStaleBadgeView } from "../shared/StaleBadge"
import { ErrorState, LoadingState } from "../shared/StateViews"
import { PayrollMonthStatusBadge } from "../shared/StatusBadge"
import { CompanyKpis } from "./CompanyKpis"
import { COST_TABLE_COLUMNS, CostTableHead, CostTree } from "./CostTree"
import { DrillDown } from "./DrillDown"
import { type CostDrillTarget, useCostStats } from "./queries"

function EmptyCostTable() {
  return (
    <div className="rounded-lg border bg-card">
      <div className="overflow-x-auto">
        <Table className="min-w-[1040px]" data-testid="cost-stats-empty-table">
          <CostTableHead />
          <TableBody>
            <TableRow>
              <TableCell
                colSpan={COST_TABLE_COLUMNS}
                className="py-8 text-center text-muted-foreground"
              >
                当前月份尚无成功核算结果，不展示零值成本树。
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
      </div>
    </div>
  )
}

/**
 * 成本统计: company KPIs, the frozen cost-path tree with inclusive roll-up,
 * the 未分配 row, current budgets with three-state alerts, and a drill-down to
 * the employees behind each row. The tree and budgets are current
 * configuration; amounts and attribution are frozen at calculation.
 */
export function CostStatsWorkspace({ companyId }: { companyId: string }) {
  const { month } = usePayrollMonth()
  const query = useCostStats(companyId, month)
  const [target, setTarget] = useState<CostDrillTarget | null>(null)

  if (query.isLoading) return <LoadingState rows={6} />
  if (query.isError || !query.data) {
    return (
      <ErrorState
        onRetry={() => {
          void query.refetch()
        }}
      />
    )
  }

  const data = query.data
  const preview =
    data.data_source === "current" &&
    data.status !== "confirmed" &&
    data.status !== "paid"

  return (
    <div className="flex flex-col gap-4" data-testid="cost-stats-workspace">
      <section className="rounded-lg border bg-card">
        <div className="flex flex-col gap-3 border-b p-4">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold">{month}</span>
            <PayrollMonthStatusBadge status={data.status} />
            <Badge variant="outline" data-testid="cost-stats-data-source">
              {payrollDataSourceLabel(data.data_source, data.snapshot_version)}
            </Badge>
            {data.data_source === "current" &&
              data.snapshot_version != null && (
                <Badge
                  variant="outline"
                  data-testid="cost-stats-unlocked-snapshot"
                >
                  存在已发快照 v{data.snapshot_version}
                </Badge>
              )}
            {preview && (
              <Badge variant="secondary" data-testid="cost-stats-preview">
                未确认月为预览口径
              </Badge>
            )}
            {data.needs_recalc && (
              <PayrollStaleBadgeView badge="needs_recalc" />
            )}
            {data.latest_run_failed && (
              <PayrollStaleBadgeView badge="last_batch_failed" />
            )}
            {data.config_stale && (
              <PayrollStaleBadgeView badge="config_updated" />
            )}
            <span className="text-sm text-muted-foreground">
              生成时间 {formatDateTimeShanghai(data.generated_at)}
            </span>
          </div>
          <p className="text-sm text-muted-foreground">
            {data.company_name} ·
            成本中心树与预算为当前配置，金额归属为核算时冻结；父级包含全部下级。
          </p>
        </div>

        <div className="space-y-3 p-4">
          {data.data_source === "none" ? (
            <div className="space-y-3" data-testid="cost-stats-no-run">
              <p
                className="rounded-md border bg-muted/30 px-3 py-2 text-sm text-muted-foreground"
                data-testid="cost-stats-no-run-status"
              >
                当前月份状态为「{PAYROLL_MONTH_STATUS_LABELS[data.status]}
                」，尚无成功核算批次；成本报表不会用零值伪造一棵树。完成核算后，报表会按冻结的成本中心路径聚合；已发月份自动读取已发快照。
              </p>
              <div className="flex flex-wrap gap-2">
                <Button asChild variant="outline">
                  <Link to="/payroll/calc">前往核算与确认</Link>
                </Button>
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
              </div>
              <EmptyCostTable />
            </div>
          ) : (
            <>
              {data.latest_run_failed && (
                <p
                  className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive"
                  data-testid="cost-stats-latest-run-failed"
                >
                  最近一次核算失败，当前展示上次成功结果。
                </p>
              )}
              {data.data_source === "snapshot" && (
                <p
                  className="rounded-md border border-sky-500/40 bg-sky-500/5 px-3 py-2 text-sm"
                  data-testid="cost-stats-snapshot-notice"
                >
                  已发放月份读取已发快照 v{data.snapshot_version}
                  （发放时间 {formatDateTimeShanghai(data.paid_at)}）
                  ；金额与归属冻结于发放时。预算仍是当前配置。
                </p>
              )}
              {(data.company_kpis.uncovered_root_count ?? 0) > 0 && (
                <p
                  className="rounded-md border border-amber-500/40 bg-amber-500/5 px-3 py-2 text-sm"
                  data-testid="cost-stats-uncovered"
                >
                  有 {data.company_kpis.uncovered_root_count ?? 0}{" "}
                  个根成本中心未设预算但其子树存在支出，公司预算未覆盖该部分。
                </p>
              )}
              <CompanyKpis kpis={data.company_kpis} />
              <CostTree
                rows={data.data}
                unassigned={data.unassigned ?? null}
                kpis={data.company_kpis}
                onDrill={setTarget}
              />
              <p
                className="text-xs text-muted-foreground"
                data-testid="cost-stats-amount-note"
              >
                金额列固定取应发、本期社保、本期个税、实发；已发是发放时点的扣减，不参与成本统计。人数为数据源中有结果的去重员工数，未做
                FTE 折算。
              </p>
            </>
          )}
        </div>
      </section>

      <DrillDown
        companyId={companyId}
        month={month}
        target={target}
        onClose={() => setTarget(null)}
      />
    </div>
  )
}
