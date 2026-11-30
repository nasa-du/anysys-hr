import type { PayrollMonthPublic, PayrollMonthSnapshotPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { formatDateShanghai } from "@/lib/datetime"
import { PAYROLL_MONTH_STATUS_LABELS } from "@/lib/payroll-enums"
import type { PayslipMode } from "./payslip-format"

interface PayslipStatusBarProps {
  mode: PayslipMode
  month: PayrollMonthPublic
  snapshot?: PayrollMonthSnapshotPublic | null
}

/**
 * The document status strip. Official is frozen to the paid snapshot; preview
 * repeats the month status, derived staleness, and the latest-run failure.
 */
export function PayslipStatusBar({
  mode,
  month,
  snapshot,
}: PayslipStatusBarProps) {
  if (mode === "official") {
    return (
      <section
        className="flex flex-wrap items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200"
        data-testid="payslip-status-bar"
      >
        <Badge className="bg-emerald-600 text-white">已发放</Badge>
        <span>发放日期 {formatDateShanghai(snapshot?.paid_at)}</span>
        <span className="text-emerald-700/80 dark:text-emerald-300/80">
          数据源 已发快照 v{snapshot?.version ?? "?"}
        </span>
      </section>
    )
  }

  return (
    <section
      className="flex flex-wrap items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200"
      data-testid="payslip-status-bar"
    >
      <Badge className="bg-amber-600 text-white">未发放 · 预览</Badge>
      <span>月份状态 {PAYROLL_MONTH_STATUS_LABELS[month.status]}</span>
      {month.needs_recalc && <Badge variant="outline">待重算</Badge>}
      {month.latest_run_failed && (
        <Badge variant="destructive">最近核算失败</Badge>
      )}
      <span className="text-amber-700/80 dark:text-amber-300/80">
        数据源 当前成功核算批次
      </span>
    </section>
  )
}
