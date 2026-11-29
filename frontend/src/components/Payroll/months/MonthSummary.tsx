import type { PayrollMonthPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { formatDateTimeShanghai } from "@/lib/datetime"
import {
  PAYROLL_ATTENDANCE_SOURCE_STATUS_LABELS,
  PAYROLL_CALC_RUN_STATUS_LABELS,
  type PayrollStaleBadge,
} from "@/lib/payroll-enums"
import { PayrollStaleBadgeView } from "../shared/StaleBadge"
import { PayrollMonthStatusBadge } from "../shared/StatusBadge"

/** Month status, counts, latest run, attendance source, and stale badges. */
export function PayrollMonthSummary({ month }: { month: PayrollMonthPublic }) {
  const badges: PayrollStaleBadge[] = []
  if (month.needs_recalc) badges.push("needs_recalc")
  if (
    month.attendance_status === "missing" ||
    month.attendance_status === "unlocked" ||
    month.attendance_status === "changed"
  ) {
    badges.push("attendance_stale")
  }
  if (month.scope_stale) badges.push("scope_changed")
  if (month.config_stale) badges.push("config_updated")
  if (month.latest_run_failed) badges.push("last_batch_failed")

  return (
    <section
      className="rounded-lg border bg-card px-5 py-4"
      data-testid="calc-month-summary"
    >
      <div className="flex flex-wrap items-center gap-2">
        <PayrollMonthStatusBadge status={month.status} />
        {badges.map((badge) => (
          <PayrollStaleBadgeView key={badge} badge={badge} />
        ))}
        {!month.exists && <Badge variant="secondary">尚未创建月份记录</Badge>}
      </div>
      <dl className="mt-4 grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <SummaryItem
          label="输入版本"
          value={`v${month.input_version}`}
          testId="calc-input-version"
        />
        <SummaryItem
          label="最近成功核算"
          value={
            month.latest_success_run
              ? `${PAYROLL_CALC_RUN_STATUS_LABELS[month.latest_success_run.status]} · ${formatDateTimeShanghai(month.latest_success_run.finished_at)}`
              : "暂无"
          }
          testId="calc-latest-success"
        />
        <SummaryItem
          label="考勤来源"
          value={
            PAYROLL_ATTENDANCE_SOURCE_STATUS_LABELS[
              month.attendance_status ?? "not_calculated"
            ]
          }
          testId="calc-attendance-status"
        />
        <SummaryItem
          label="最近批次"
          value={
            month.latest_calc_run
              ? `${PAYROLL_CALC_RUN_STATUS_LABELS[month.latest_calc_run.status]} · ${formatDateTimeShanghai(month.latest_calc_run.started_at)}`
              : "暂无"
          }
          testId="calc-latest-run"
        />
        <SummaryItem
          label="员工 / 结果"
          value={`${month.counts?.employee_count ?? 0} / ${month.counts?.result_count ?? 0}`}
          testId="calc-counts"
        />
        <SummaryItem
          label="负实发"
          value={String(month.counts?.negative_net_count ?? 0)}
          testId="calc-negative-net"
        />
        <SummaryItem
          label="生效导入批次"
          value={
            month.active_batch
              ? `${month.active_batch.valid_records} 条有效 · ${
                  month.active_batch.file_name ?? "粘贴内容"
                }`
              : "无"
          }
          testId="calc-active-batch"
        />
        <SummaryItem
          label="最新发放快照"
          value={
            month.latest_snapshot
              ? `v${month.latest_snapshot.version} · ${formatDateTimeShanghai(month.latest_snapshot.paid_at)}`
              : "暂无"
          }
          testId="calc-latest-snapshot"
        />
      </dl>
      {month.unlock_reason && (
        <p className="mt-3 text-sm text-muted-foreground">
          最近解锁原因：{month.unlock_reason}
        </p>
      )}
    </section>
  )
}

function SummaryItem({
  label,
  value,
  testId,
}: {
  label: string
  value: string
  testId: string
}) {
  return (
    <div data-testid={testId}>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="font-medium">{value}</dd>
    </div>
  )
}
