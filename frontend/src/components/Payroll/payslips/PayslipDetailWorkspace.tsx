import { Link } from "@tanstack/react-router"
import { ArrowLeft, Download } from "lucide-react"

import { Button } from "@/components/ui/button"
import { LoadingButton } from "@/components/ui/loading-button"
import { usePayrollMonth } from "@/contexts/PayrollMonthContext"
import useCustomToast from "@/hooks/useCustomToast"
import { getRequestErrorMessage } from "@/lib/api-error"
import { usePayrollMonth as usePayrollMonthQuery } from "../months/queries"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import { PayslipDocument } from "./PayslipDocument"
import { PayslipModeFallback } from "./PayslipModeFallback"
import { PayslipModeSwitch } from "./PayslipModeSwitch"
import { PayslipStatusBar } from "./PayslipStatusBar"
import {
  type PayslipSource,
  payslipModeState,
  previewSource,
  snapshotSource,
} from "./payslip-format"
import {
  useDownloadPayslip,
  usePayslipSnapshot,
  usePreviewPayslipDetail,
} from "./queries"
import type { PayslipSearch } from "./search"

interface PayslipDetailWorkspaceProps {
  employeeId: string
  search: PayslipSearch
  onSearchChange: (patch: Partial<PayslipSearch>) => void
}

/**
 * 工资条详情: one employee's official or preview document, its fixed summary,
 * and the server-rendered PDF download.
 */
export function PayslipDetailWorkspace({
  employeeId,
  search,
  onSearchChange,
}: PayslipDetailWorkspaceProps) {
  const { month, company, companyId } = usePayrollMonth()
  const activeCompanyId = companyId ?? ""
  const { showErrorToast, showSuccessToast } = useCustomToast()

  const monthQuery = usePayrollMonthQuery(activeCompanyId, month)
  const monthData = monthQuery.data
  const { effectiveMode, availability } = payslipModeState(
    monthData,
    search.mode,
  )

  const snapshotQuery = usePayslipSnapshot(
    activeCompanyId,
    effectiveMode === "official" ? monthData?.latest_snapshot?.id : null,
  )
  const previewQuery = usePreviewPayslipDetail(
    activeCompanyId,
    month,
    effectiveMode === "preview" ? employeeId : null,
  )
  const download = useDownloadPayslip(
    activeCompanyId,
    month,
    effectiveMode ?? "preview",
  )

  if (monthQuery.isLoading) return <LoadingState rows={6} />
  if (monthQuery.isError || !monthData) {
    return (
      <ErrorState
        onRetry={() => {
          void monthQuery.refetch()
        }}
      />
    )
  }

  if (effectiveMode === null) {
    return (
      <div data-testid="payslip-detail-workspace">
        <EmptyState
          title="该月份暂无可用工资条"
          message="请先在「核算与确认」完成核算，或等待月份发放后再查看工资条。"
          action={
            <Button asChild>
              <Link to="/payroll/calc">前往核算与确认</Link>
            </Button>
          }
        />
      </div>
    )
  }

  if (effectiveMode === "official" && snapshotQuery.isLoading) {
    return <LoadingState rows={6} />
  }
  if (effectiveMode === "official" && snapshotQuery.isError) {
    return (
      <ErrorState
        onRetry={() => {
          void snapshotQuery.refetch()
        }}
      />
    )
  }
  if (effectiveMode === "preview" && previewQuery.isLoading) {
    return <LoadingState rows={6} />
  }
  if (effectiveMode === "preview" && previewQuery.isError) {
    return (
      <div data-testid="payslip-detail-workspace">
        <EmptyState
          title="无法生成预览工资条"
          message={getRequestErrorMessage(previewQuery.error)}
          action={
            <Button asChild variant="outline">
              <Link to="/payroll/results">前往工资列表</Link>
            </Button>
          }
        />
      </div>
    )
  }

  let source: PayslipSource | null = null
  let calcRunId: string | undefined
  if (effectiveMode === "official") {
    source = snapshotSource(snapshotQuery.data?.payload, employeeId)
  } else if (previewQuery.data) {
    source = previewSource(previewQuery.data)
    calcRunId = previewQuery.data.run.id
  }

  if (source === null) {
    return (
      <div data-testid="payslip-detail-workspace">
        <EmptyState
          title="员工不在该工资条数据源中"
          message="该员工不在已发快照或当前核算范围内，请返回工资条列表重新选择。"
          action={
            <Button asChild variant="outline">
              <Link to="/payroll/payslips" search={{ mode: effectiveMode }}>
                返回工资条列表
              </Link>
            </Button>
          }
        />
      </div>
    )
  }

  const handleDownload = () => {
    download.mutate(
      {
        employeeId,
        employeeNo: source.employeeNo,
        employeeName: source.employeeName,
        calcRunId,
      },
      {
        onSuccess: () => showSuccessToast("工资条已下载。"),
        onError: (error) => {
          showErrorToast(
            error instanceof Error ? error.message : "工资条生成失败，请重试。",
          )
        },
      },
    )
  }

  return (
    <div className="space-y-4" data-testid="payslip-detail-workspace">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Button asChild variant="ghost" size="sm">
          <Link to="/payroll/payslips" search={{ mode: effectiveMode }}>
            <ArrowLeft className="mr-1 size-4" />
            返回工资条列表
          </Link>
        </Button>
        <div className="flex flex-wrap items-center gap-3">
          <PayslipModeSwitch
            mode={effectiveMode}
            available={availability}
            onChange={(mode) => onSearchChange({ mode })}
          />
          <LoadingButton
            type="button"
            loading={download.isPending}
            data-testid="payslip-download"
            onClick={handleDownload}
          >
            <Download className="mr-1 size-4" />
            下载 PDF
          </LoadingButton>
        </div>
      </div>

      <PayslipModeFallback requested={search.mode} mode={effectiveMode} />

      <PayslipStatusBar
        mode={effectiveMode}
        month={monthData}
        snapshot={snapshotQuery.data}
      />
      <PayslipDocument
        source={source}
        month={month}
        companyName={company?.company_name ?? ""}
      />
    </div>
  )
}
