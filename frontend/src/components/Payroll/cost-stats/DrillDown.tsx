import { Link } from "@tanstack/react-router"
import { ChevronLeft, ChevronRight, ListFilter } from "lucide-react"
import { useEffect, useState } from "react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { payrollDataSourceLabel } from "../shared/data-source"
import { formatMoney } from "../shared/number-format"
import { ErrorState, LoadingState } from "../shared/StateViews"
import { type CostDrillTarget, useCostStatEmployees } from "./queries"

const PAGE_SIZE = 50

interface DrillDownProps {
  companyId: string
  month: string
  target: CostDrillTarget | null
  onClose: () => void
}

function totalsCard(label: string, value: string, testId: string) {
  return (
    <div key={testId} className="rounded-md border bg-card px-3 py-2">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div
        className="font-mono text-base font-semibold tabular-nums"
        data-testid={testId}
      >
        {value}
      </div>
    </div>
  )
}

/**
 * Employees behind one cost row. Attribution always comes from the frozen
 * path of the report's data source; an unassigned row lists employees whose
 * path is empty. The footer deep-links to the payroll list with the same
 * cost-center filter preselected.
 */
export function DrillDown({
  companyId,
  month,
  target,
  onClose,
}: DrillDownProps) {
  const [page, setPage] = useState(0)
  useEffect(() => {
    setPage(0)
  }, [])
  const query = useCostStatEmployees(
    companyId,
    month,
    target,
    page * PAGE_SIZE,
    PAGE_SIZE,
  )
  const data = query.data
  const totalPages = data ? Math.max(1, Math.ceil(data.count / PAGE_SIZE)) : 1
  const title =
    target?.kind === "unassigned"
      ? "成本下钻 · 未分配"
      : `成本下钻 · ${target?.costOrgName ?? ""}`

  return (
    <Sheet
      open={target !== null}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <SheetContent
        className="flex w-full flex-col gap-0 overflow-y-auto sm:max-w-5xl"
        data-testid="cost-drill-down"
      >
        <SheetHeader>
          <SheetTitle>{title}</SheetTitle>
          <SheetDescription>
            {month} · 与成本报表使用同一数据源 · 金额与归属按核算时冻结
          </SheetDescription>
        </SheetHeader>
        <div className="flex flex-col gap-4 px-4 pb-6">
          {target === null ? null : query.isLoading ? (
            <LoadingState rows={4} />
          ) : query.isError || !data ? (
            <ErrorState
              onRetry={() => {
                void query.refetch()
              }}
            />
          ) : (
            <>
              <div
                className="grid grid-cols-2 gap-2 sm:grid-cols-5"
                data-testid="cost-drill-totals"
              >
                {totalsCard(
                  "人数",
                  String(data.totals.headcount),
                  "cost-drill-headcount",
                )}
                {totalsCard(
                  "应发",
                  formatMoney(data.totals.gross),
                  "cost-drill-gross",
                )}
                {totalsCard(
                  "本期社保",
                  formatMoney(data.totals.social_this),
                  "cost-drill-social",
                )}
                {totalsCard(
                  "本期个税",
                  formatMoney(data.totals.tax),
                  "cost-drill-tax",
                )}
                {totalsCard(
                  "实发",
                  formatMoney(data.totals.net),
                  "cost-drill-net",
                )}
              </div>

              {target.kind === "unassigned" && (
                <p className="rounded-md border border-amber-500/40 bg-amber-500/5 px-3 py-2 text-sm">
                  未分配支出计入公司合计，但不参与任何成本中心预算或预警。请到基础管理为员工补设成本中心。
                </p>
              )}

              <div className="flex flex-wrap items-center gap-2 text-sm">
                <Badge variant="outline" data-testid="cost-drill-source">
                  {payrollDataSourceLabel(
                    data.data_source,
                    data.snapshot_version,
                  )}
                </Badge>
                <span
                  className="text-muted-foreground"
                  data-testid="cost-drill-count"
                >
                  共 {data.count} 人
                </span>
              </div>

              <div className="overflow-x-auto rounded-md border">
                <Table className="min-w-[880px]">
                  <TableHeader>
                    <TableRow>
                      <TableHead>工号</TableHead>
                      <TableHead>姓名</TableHead>
                      <TableHead>部门</TableHead>
                      <TableHead>岗位</TableHead>
                      <TableHead>成本归属</TableHead>
                      <TableHead className="text-right">应发</TableHead>
                      <TableHead className="text-right">社保</TableHead>
                      <TableHead className="text-right">个税</TableHead>
                      <TableHead className="text-right">实发</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.data.length === 0 ? (
                      <TableRow>
                        <TableCell
                          colSpan={9}
                          className="py-8 text-center text-muted-foreground"
                        >
                          该成本中心下没有员工结果。
                        </TableCell>
                      </TableRow>
                    ) : (
                      data.data.map((row) => (
                        <TableRow
                          key={row.employee_id}
                          data-testid={`cost-drill-employee-${row.employee_no}`}
                        >
                          <TableCell className="font-mono text-xs">
                            {row.employee_no}
                          </TableCell>
                          <TableCell>{row.employee_name}</TableCell>
                          <TableCell>{row.dept_name}</TableCell>
                          <TableCell>{row.position_name}</TableCell>
                          <TableCell>
                            {row.cost_org_name ?? (
                              <span className="text-muted-foreground">
                                未分配
                              </span>
                            )}
                          </TableCell>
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
                            {formatMoney(row.net)}
                          </TableCell>
                        </TableRow>
                      ))
                    )}
                  </TableBody>
                </Table>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    data-testid="cost-drill-prev"
                    disabled={page <= 0}
                    onClick={() =>
                      setPage((current) => Math.max(0, current - 1))
                    }
                  >
                    <ChevronLeft className="mr-1 size-4" />
                    上一页
                  </Button>
                  <span>
                    第 {page + 1} / {totalPages} 页
                  </span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    data-testid="cost-drill-next"
                    disabled={page + 1 >= totalPages}
                    onClick={() => setPage((current) => current + 1)}
                  >
                    下一页
                    <ChevronRight className="ml-1 size-4" />
                  </Button>
                </div>
                <Button asChild variant="outline" size="sm">
                  <Link
                    to="/payroll/results"
                    data-testid="cost-drill-to-list"
                    search={
                      target.kind === "unassigned"
                        ? { month, unassigned: true }
                        : {
                            month,
                            cost_org_id: target.costOrgId,
                            include_descendants: true,
                          }
                    }
                  >
                    <ListFilter className="mr-1 size-4" />
                    在工资列表中筛选
                  </Link>
                </Button>
              </div>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}
