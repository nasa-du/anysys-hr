import { Link } from "@tanstack/react-router"
import { Columns3, Download, Pencil, RefreshCw } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"

import type { PayrollResultRowPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { LoadingButton } from "@/components/ui/loading-button"
import { usePayrollMonth } from "@/contexts/PayrollMonthContext"
import useCustomToast from "@/hooks/useCustomToast"
import {
  PAYROLL_MONTH_STATUS_LABELS,
  type PayrollMonthStatus,
} from "@/lib/payroll-enums"
import { ManualInputDrawer } from "../imports/ManualInputDrawer"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import { ColumnSettingsDialog } from "./ColumnSettingsDialog"
import {
  type ResultFilters,
  useExportPayrollDetail,
  usePayrollResults,
} from "./queries"
import { ResultDetailDrawer } from "./ResultDetailDrawer"
import { ResultFilters as Filters } from "./ResultFilters"
import { ResultTable } from "./ResultTable"
import type { ResultsSearch } from "./search"

const PAGE_SIZE = 50

interface ResultsWorkspaceProps {
  companyId: string
  search: ResultsSearch
  onSearchChange: (patch: Partial<ResultsSearch>) => void
}

function statusEditable(status: PayrollMonthStatus): boolean {
  return status === "draft" || status === "calculated"
}

/**
 * 工资列表: month status, filters, dynamic columns, totals, detail drawer,
 * manual input, and the payroll-detail Excel export.
 */
export function ResultsWorkspace({
  companyId,
  search,
  onSearchChange,
}: ResultsWorkspaceProps) {
  const { month } = usePayrollMonth()
  const { showErrorToast, showSuccessToast } = useCustomToast()
  const [selectedEmployeeId, setSelectedEmployeeId] = useState<string | null>(
    null,
  )
  const [manualOpen, setManualOpen] = useState(false)
  const [columnsOpen, setColumnsOpen] = useState(false)
  const [hidden, setHidden] = useState<Set<string>>(() => new Set())
  const previousCompanyId = useRef(companyId)

  const page = search.page ?? 1
  const filters: ResultFilters = {
    deptId: search.dept_id,
    positionId: search.position_id,
    costOrgId: search.cost_org_id,
    includeDescendants: search.include_descendants,
    unassigned: search.unassigned,
    keyword: search.keyword,
    sort: search.sort,
  }
  const query = usePayrollResults(companyId, month, {
    ...filters,
    skip: (page - 1) * PAGE_SIZE,
    limit: PAGE_SIZE,
  })
  const exportMutation = useExportPayrollDetail(companyId, month)
  const data = query.data

  // A company switch is a new data scope; clearing the filters prevents the
  // previous company's department/cost-center ids from leaking into this one.
  useEffect(() => {
    if (previousCompanyId.current === companyId) return
    previousCompanyId.current = companyId
    onSearchChange({
      month,
      dept_id: undefined,
      position_id: undefined,
      cost_org_id: undefined,
      include_descendants: undefined,
      unassigned: undefined,
      keyword: undefined,
      sort: undefined,
      page: undefined,
    })
  }, [companyId, month, onSearchChange])

  const visibleFieldKeys = useMemo(
    () =>
      (data?.fields ?? [])
        .filter((field) => field.visible && !hidden.has(field.field_key))
        .map((field) => field.field_key),
    [data?.fields, hidden],
  )

  const applyFilters = (patch: Partial<ResultFilters>) => {
    const mapped: Partial<ResultsSearch> = { month, page: undefined }
    if ("deptId" in patch) mapped.dept_id = patch.deptId ?? undefined
    if ("positionId" in patch)
      mapped.position_id = patch.positionId ?? undefined
    if ("costOrgId" in patch) mapped.cost_org_id = patch.costOrgId ?? undefined
    if ("includeDescendants" in patch) {
      mapped.include_descendants = patch.includeDescendants
    }
    if ("unassigned" in patch) mapped.unassigned = patch.unassigned
    if ("keyword" in patch) mapped.keyword = patch.keyword
    if ("sort" in patch) mapped.sort = patch.sort ?? undefined
    onSearchChange(mapped)
  }

  const toggleColumn = (fieldKey: string) => {
    setHidden((current) => {
      const next = new Set(current)
      if (next.has(fieldKey)) next.delete(fieldKey)
      else next.add(fieldKey)
      return next
    })
  }

  const resetColumns = () => setHidden(new Set())

  const handleExport = () => {
    exportMutation.mutate(filters, {
      onSuccess: () => showSuccessToast("工资明细已导出。"),
      onError: (error) => {
        showErrorToast(
          error instanceof Error ? error.message : "导出失败，请稍后重试。",
        )
      },
    })
  }

  if (query.isLoading) return <LoadingState rows={6} />
  if (query.isError || !data) {
    return (
      <ErrorState
        onRetry={() => {
          void query.refetch()
        }}
      />
    )
  }

  const dataSourceLabel =
    data.data_source === "snapshot"
      ? `已发快照 v${data.snapshot_version ?? "?"}`
      : data.data_source === "current"
        ? "当前成功核算批次"
        : "无成功核算结果"

  if (data.data_source === "none") {
    return (
      <div className="space-y-4" data-testid="results-workspace">
        <section
          className="rounded-lg border bg-card p-4"
          data-testid="results-no-run"
        >
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="secondary">
              {PAYROLL_MONTH_STATUS_LABELS[data.month.status]}
            </Badge>
            <Badge variant="outline">{dataSourceLabel}</Badge>
          </div>
          <div className="mt-3 space-y-1 text-sm" data-testid="results-reasons">
            {data.reasons.length > 0 ? (
              data.reasons.map((reason) => (
                <div key={reason.code} className="text-muted-foreground">
                  {reason.message}
                </div>
              ))
            ) : (
              <div className="text-muted-foreground">
                该月份尚无成功核算结果。
              </div>
            )}
          </div>
        </section>
        <EmptyState
          title="还没有可展示的薪资结果"
          message="先在「月度导入」提交当月输入，并在「核算与确认」通过检查后开始核算。"
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Button asChild variant="outline">
                <Link to="/payroll/imports">前往月度导入</Link>
              </Button>
              <Button asChild>
                <Link to="/payroll/calc">前往核算与确认</Link>
              </Button>
              <Button
                type="button"
                variant="outline"
                data-testid="results-no-run-manual"
                onClick={() => setManualOpen(true)}
              >
                <Pencil className="mr-1 size-4" />
                手工录入
              </Button>
            </div>
          }
        />
        <ManualInputDrawer
          open={manualOpen}
          onOpenChange={setManualOpen}
          companyId={companyId}
          month={month}
          editable={statusEditable(data.month.status)}
        />
      </div>
    )
  }

  const totalPages = Math.max(1, Math.ceil(data.count / PAGE_SIZE))
  const currentMonth = data.month

  return (
    <div className="flex flex-col gap-4" data-testid="results-workspace">
      <section className="rounded-lg border bg-card" data-testid="results-card">
        <div className="flex flex-col gap-3 border-b p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold">{month}</span>
            <Badge variant="outline" data-testid="results-data-source">
              {dataSourceLabel}
            </Badge>
            <Badge variant="secondary" data-testid="results-visible-columns">
              {visibleFieldKeys.length} 列可见
            </Badge>
            <span
              className="text-sm text-muted-foreground"
              data-testid="results-count"
            >
              共 {data.count} 人 · 合计 {data.totals.employee_count} 人
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="results-column-settings"
              onClick={() => setColumnsOpen(true)}
            >
              <Columns3 className="mr-1 size-4" />
              列设置
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="results-manual-input"
              onClick={() => setManualOpen(true)}
            >
              <Pencil className="mr-1 size-4" />
              手工录入
            </Button>
            <LoadingButton
              type="button"
              size="sm"
              loading={exportMutation.isPending}
              data-testid="results-export"
              onClick={handleExport}
            >
              <Download className="mr-1 size-4" />
              导出明细
            </LoadingButton>
          </div>
        </div>

        <div className="space-y-3 p-4">
          {data.month.latest_run_failed && (
            <div
              className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive"
              data-testid="results-latest-run-failed"
            >
              最近一次核算失败，当前展示上次成功结果。
            </div>
          )}
          {data.month.needs_recalc && (
            <div
              className="rounded-md border border-amber-500/40 bg-amber-500/5 px-3 py-2 text-sm"
              data-testid="results-notice-needs-recalc"
            >
              当前结果早于最近一次输入、考勤或范围变化；列表仍展示上次成功结果，确认与发放已阻断，请重新核算。
            </div>
          )}
          {data.data_source === "snapshot" && (
            <div
              className="rounded-md border border-sky-500/40 bg-sky-500/5 px-3 py-2 text-sm"
              data-testid="results-notice-snapshot"
            >
              已发放月份读取已发快照 v{data.snapshot_version}
              ；字段标签、顺序与显隐为发放时冻结值。
            </div>
          )}
          {data.data_source === "current" && currentMonth.has_paid_snapshot && (
            <div
              className="rounded-md border border-sky-500/40 bg-sky-500/5 px-3 py-2 text-sm"
              data-testid="results-notice-unlocked"
            >
              该月份存在已发快照 v{currentMonth.latest_snapshot?.version ?? "?"}
              ；当前展示解锁后的当前核算结果，官方工资条仍读取已发快照。
            </div>
          )}

          <Filters
            companyId={companyId}
            value={filters}
            onChange={applyFilters}
          />

          <ResultTable
            fields={data.fields}
            visibleFieldKeys={visibleFieldKeys}
            rows={data.data}
            totals={data.totals}
            sort={search.sort}
            onSort={(sort) =>
              applyFilters({ sort: sort === "employee_no" ? undefined : sort })
            }
            onOpenRow={(row: PayrollResultRowPublic) =>
              setSelectedEmployeeId(row.employee.employee_id)
            }
          />

          <div className="flex flex-col gap-2 text-sm text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
            <span>
              列顺序与显隐来自全局字段定义；合计按当前筛选后的全部结果计算，不受分页影响。
            </span>
            <div
              className="flex items-center gap-2"
              data-testid="results-pagination"
            >
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={page <= 1}
                data-testid="results-prev"
                onClick={() =>
                  onSearchChange({
                    month,
                    page: page - 1 > 1 ? page - 1 : undefined,
                  })
                }
              >
                上一页
              </Button>
              <span>
                第 {page} / {totalPages} 页
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={page >= totalPages}
                data-testid="results-next"
                onClick={() => onSearchChange({ month, page: page + 1 })}
              >
                下一页
              </Button>
            </div>
          </div>

          {data.count === 0 && (
            <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
              没有符合筛选条件的员工。
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() =>
                  applyFilters({
                    deptId: undefined,
                    positionId: undefined,
                    costOrgId: undefined,
                    includeDescendants: undefined,
                    unassigned: undefined,
                    keyword: undefined,
                  })
                }
              >
                <RefreshCw className="mr-1 size-3" />
                清除筛选
              </Button>
            </div>
          )}
        </div>
      </section>

      <ColumnSettingsDialog
        open={columnsOpen}
        onOpenChange={setColumnsOpen}
        fields={data.fields}
        hidden={hidden}
        onToggle={toggleColumn}
        onReset={resetColumns}
      />
      <ResultDetailDrawer
        companyId={companyId}
        month={month}
        employeeId={selectedEmployeeId}
        onClose={() => setSelectedEmployeeId(null)}
      />
      <ManualInputDrawer
        open={manualOpen}
        onOpenChange={setManualOpen}
        companyId={companyId}
        month={month}
        editable={statusEditable(data.month.status)}
      />
    </div>
  )
}
