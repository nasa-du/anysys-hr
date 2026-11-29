import { AlertTriangle, CalendarDays } from "lucide-react"

import type { ImportMonthContextPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { formatDateTimeShanghai } from "@/lib/datetime"
import {
  PAYROLL_ATTENDANCE_FIELD_LABELS,
  PAYROLL_ATTENDANCE_LOCK_LABELS,
} from "@/lib/payroll-enums"

const ATTENDANCE_BADGE: Record<
  ImportMonthContextPublic["attendance_status"],
  "default" | "secondary" | "destructive" | "outline"
> = {
  locked: "default",
  unlocked: "outline",
  missing: "destructive",
}

interface AttendanceSourceCardProps {
  context: ImportMonthContextPublic | null | undefined
}

/** Read-only attendance source card (spec 13.2 月度导入). */
export function AttendanceSourceCard({ context }: AttendanceSourceCardProps) {
  const status = context?.attendance_status ?? "missing"
  const sample = context?.attendance_sample ?? null
  return (
    <section
      className="rounded-lg border bg-card"
      data-testid="import-attendance-card"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b px-5 py-4">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            <CalendarDays className="size-4" />
            考勤来源
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">
            只读 · 来自考勤模块已锁定月汇总
          </p>
        </div>
        <Badge
          variant={ATTENDANCE_BADGE[status]}
          data-testid="attendance-badge"
        >
          {PAYROLL_ATTENDANCE_LOCK_LABELS[status]}
        </Badge>
      </div>
      <div className="space-y-4 px-5 py-4">
        <div className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
          <div>
            <div className="text-muted-foreground">考勤月</div>
            <div className="font-medium">{context?.month ?? "—"}</div>
          </div>
          <div>
            <div className="text-muted-foreground">锁定快照</div>
            <div className="font-medium">
              {context?.attendance_snapshot_version != null
                ? `v${context.attendance_snapshot_version}`
                : "—"}
            </div>
          </div>
          <div>
            <div className="text-muted-foreground">汇总人数</div>
            <div className="font-medium">
              {context?.attendance_summary_count ?? 0} 人
            </div>
          </div>
          <div>
            <div className="text-muted-foreground">锁定时间</div>
            <div className="font-medium">
              {context?.attendance_locked_at
                ? formatDateTimeShanghai(context.attendance_locked_at)
                : "—"}
            </div>
          </div>
        </div>

        {status === "missing" && (
          <div
            className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm"
            data-testid="attendance-missing-notice"
          >
            <AlertTriangle className="mt-0.5 size-4 text-destructive" />
            <span>
              考勤月不存在。可以导入薪资自有列，但不能核算；请先到考勤管理完成月结。
            </span>
          </div>
        )}
        {status === "unlocked" && (
          <div
            className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/5 px-3 py-2 text-sm"
            data-testid="attendance-unlocked-notice"
          >
            <AlertTriangle className="mt-0.5 size-4 text-amber-600" />
            <span>
              考勤月未锁定。可以导入薪资自有列，但不能核算；请先到考勤管理完成月结。
            </span>
          </div>
        )}

        {status === "locked" && sample && (
          <div>
            <div className="mb-2 text-sm font-medium">
              考勤自有 9 值
              <span className="ml-1 font-normal text-muted-foreground">
                （示例：{sample.employee_name}）
              </span>
            </div>
            <div
              className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5"
              data-testid="attendance-sample-values"
            >
              {Object.entries(sample.values).map(([key, value]) => (
                <div
                  key={key}
                  className="rounded-md border bg-muted/30 px-3 py-2"
                >
                  <div className="text-xs text-muted-foreground">
                    {PAYROLL_ATTENDANCE_FIELD_LABELS[key] ?? key}
                  </div>
                  <div className="text-right font-mono text-sm">{value}</div>
                </div>
              ))}
            </div>
          </div>
        )}

        <p className="text-xs text-muted-foreground">
          文件中的同名列会被识别但不生效；考勤值始终由考勤模块提供。
        </p>
      </div>
    </section>
  )
}
