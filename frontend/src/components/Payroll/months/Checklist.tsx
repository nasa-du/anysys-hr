import { AlertTriangle, CheckCircle2, XCircle } from "lucide-react"

import type { PayrollChecklistPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import {
  PAYROLL_CHECKLIST_STATUS_LABELS,
  type PayrollChecklistStatus,
} from "@/lib/payroll-enums"

const STATUS_ICONS: Record<PayrollChecklistStatus, typeof CheckCircle2> = {
  pass: CheckCircle2,
  warn: AlertTriangle,
  block: XCircle,
}

const STATUS_CLASSES: Record<PayrollChecklistStatus, string> = {
  pass: "text-emerald-600 dark:text-emerald-400",
  warn: "text-amber-600 dark:text-amber-400",
  block: "text-destructive",
}

const STATUS_BADGE: Record<
  PayrollChecklistStatus,
  "default" | "secondary" | "destructive" | "outline"
> = {
  pass: "secondary",
  warn: "outline",
  block: "destructive",
}

function GateBadge({ label, enabled }: { label: string; enabled: boolean }) {
  return (
    <Badge
      variant={enabled ? "default" : "secondary"}
      data-testid={`gate-${label}`}
    >
      {label} {enabled ? "可以" : "不可"}
    </Badge>
  )
}

/** Calculation prerequisites and confirmation/payment gates. */
export function PayrollChecklistPanel({
  checklist,
}: {
  checklist: PayrollChecklistPublic
}) {
  const checks = checklist.checks ?? []
  const warnings = checklist.warnings ?? []

  return (
    <section
      className="rounded-lg border bg-card"
      data-testid="payroll-checklist"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-4">
        <div>
          <h2 className="text-lg font-semibold">核算检查项</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            阻塞项通过后才能核算；确认与发放还会校验输入、考勤与范围是否变化。
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <GateBadge label="核算" enabled={checklist.can_calculate} />
          <GateBadge label="确认" enabled={checklist.can_confirm} />
          <GateBadge label="发放" enabled={checklist.can_pay} />
        </div>
      </div>

      <ul className="divide-y">
        {checks.map((item) => {
          const status = item.status as PayrollChecklistStatus
          const Icon = STATUS_ICONS[status]
          return (
            <li
              key={item.code}
              className="flex flex-col gap-1 px-5 py-3 sm:flex-row sm:items-start sm:gap-3"
              data-testid={`checklist-${item.code}`}
            >
              <Icon
                aria-hidden="true"
                className={`mt-0.5 size-4 shrink-0 ${STATUS_CLASSES[status]}`}
              />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{item.label}</span>
                  <Badge
                    variant={STATUS_BADGE[status]}
                    data-testid={`checklist-status-${item.code}`}
                  >
                    {PAYROLL_CHECKLIST_STATUS_LABELS[status]}
                  </Badge>
                  {(item.count ?? 0) > 0 && (
                    <span className="text-xs text-muted-foreground">
                      影响 {item.count}
                    </span>
                  )}
                </div>
                <p className="text-sm text-muted-foreground">{item.message}</p>
                {(item.blockers?.length ?? 0) > 0 && (
                  <ul className="mt-1 flex flex-wrap gap-1 text-xs text-muted-foreground">
                    {(item.blockers ?? []).map((blocker) => (
                      <li
                        key={`${item.code}-${blocker.id}`}
                        className="rounded border bg-muted/30 px-2 py-0.5"
                      >
                        {blocker.label}
                      </li>
                    ))}
                    {(item.blocker_count ?? 0) >
                      (item.blockers?.length ?? 0) && (
                      <li className="px-2 py-0.5">
                        等共 {item.blocker_count} 项
                      </li>
                    )}
                  </ul>
                )}
              </div>
            </li>
          )
        })}
      </ul>

      {warnings.length > 0 && (
        <div
          className="border-t bg-amber-500/5 px-5 py-4"
          data-testid="checklist-warnings"
        >
          <h3 className="text-sm font-semibold">警告（不阻塞确认与发放）</h3>
          <ul className="mt-2 space-y-1 text-sm text-muted-foreground">
            {warnings.map((warning, index) => (
              <li key={`${warning.code}-${index}`}>
                {warning.employee_no
                  ? `${warning.employee_no} ${warning.employee_name ?? ""}：`
                  : ""}
                {warning.message}
                {(warning.count ?? 0) > 1 ? `（${warning.count} 项）` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
