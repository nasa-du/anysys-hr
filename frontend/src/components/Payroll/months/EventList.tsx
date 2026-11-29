import type { PayrollMonthEventPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { formatDateTimeShanghai } from "@/lib/datetime"
import {
  PAYROLL_MONTH_EVENT_LABELS,
  PAYROLL_MONTH_STATUS_LABELS,
} from "@/lib/payroll-enums"
import { EmptyState } from "../shared/StateViews"

/** Append-only confirmation, payment, and unlock audit. */
export function PayrollEventList({
  events,
}: {
  events: PayrollMonthEventPublic[]
}) {
  return (
    <section className="rounded-lg border bg-card" data-testid="month-events">
      <div className="border-b px-5 py-4">
        <h2 className="text-lg font-semibold">月份事件</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          确认、取消确认、发放与解锁都会追加事件；核算由核算批次记录。
        </p>
      </div>
      {events.length === 0 ? (
        <div className="px-5 py-4">
          <EmptyState
            title="暂无月份事件"
            message="确认、发放或解锁后，这里会显示操作人、时间与原因。"
          />
        </div>
      ) : (
        <ul className="divide-y">
          {events.map((event) => (
            <li
              className="flex flex-col gap-1 px-5 py-3 sm:flex-row sm:items-center sm:justify-between"
              data-testid="month-event-row"
              key={event.id}
            >
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">
                  {PAYROLL_MONTH_EVENT_LABELS[event.event]}
                </Badge>
                <span className="text-sm">
                  {PAYROLL_MONTH_STATUS_LABELS[event.from_status]} →{" "}
                  {PAYROLL_MONTH_STATUS_LABELS[event.to_status]}
                </span>
                <span className="text-xs text-muted-foreground">
                  操作人 {event.operator_name ?? "—"}
                </span>
              </div>
              <div className="text-xs text-muted-foreground">
                {formatDateTimeShanghai(event.created_at)}
                {event.reason ? ` · 原因：${event.reason}` : ""}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
