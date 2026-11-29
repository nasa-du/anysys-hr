import type { PayrollMonthSnapshotBriefPublic } from "@/client"
import { formatDateTimeShanghai } from "@/lib/datetime"
import { formatMoney } from "../shared/number-format"
import { EmptyState } from "../shared/StateViews"

/** Paid snapshot versions; unlock retains them and payment appends. */
export function PayrollSnapshotList({
  snapshots,
}: {
  snapshots: PayrollMonthSnapshotBriefPublic[]
}) {
  return (
    <section
      className="rounded-lg border bg-card"
      data-testid="month-snapshots"
    >
      <div className="border-b px-5 py-4">
        <h2 className="text-lg font-semibold">发放快照</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          每次发放追加一个自包含版本；解锁不会删除快照。
        </p>
      </div>
      {snapshots.length === 0 ? (
        <div className="px-5 py-4">
          <EmptyState
            title="暂无发放快照"
            message="发放薪资月份后会生成正式快照。"
          />
        </div>
      ) : (
        <ul className="divide-y">
          {snapshots.map((snapshot) => (
            <li
              className="flex flex-wrap items-center justify-between gap-2 px-5 py-3"
              data-testid="month-snapshot-row"
              key={snapshot.id}
            >
              <span className="text-sm font-medium">
                版本 v{snapshot.version}
              </span>
              <span className="text-xs text-muted-foreground">
                {formatDateTimeShanghai(snapshot.paid_at)} ·{" "}
                {snapshot.paid_by_name} · {snapshot.headcount ?? 0} 人
              </span>
              <span className="text-sm">
                实发合计{" "}
                <span className="font-medium">
                  {formatMoney(snapshot.totals?.net)}
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
