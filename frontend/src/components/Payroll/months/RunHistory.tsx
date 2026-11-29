import { useState } from "react"

import type { PayrollCalcRunPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { formatDateTimeShanghai } from "@/lib/datetime"
import {
  PAYROLL_CALC_RUN_STATUS_LABELS,
  PAYROLL_CALC_RUN_TRIGGER_LABELS,
} from "@/lib/payroll-enums"
import { formatMoney } from "../shared/number-format"
import { EmptyState } from "../shared/StateViews"
import { PayrollRunIssues } from "./RunIssues"

const STATUS_VARIANT: Record<
  PayrollCalcRunPublic["status"],
  "default" | "secondary" | "destructive" | "outline"
> = {
  running: "outline",
  succeeded: "default",
  failed: "destructive",
}

/** Every calculation attempt, including failed runs retained for audit. */
export function PayrollRunHistory({ runs }: { runs: PayrollCalcRunPublic[] }) {
  const [selected, setSelected] = useState<PayrollCalcRunPublic | null>(null)

  return (
    <section
      className="rounded-lg border bg-card"
      data-testid="calc-run-history"
    >
      <div className="border-b px-5 py-4">
        <h2 className="text-lg font-semibold">核算历史</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          每次核算都会保留批次；失败批次不改变月份状态，也不覆盖当前结果。
        </p>
      </div>

      {runs.length === 0 ? (
        <div className="px-5 py-4">
          <EmptyState
            title="暂无核算批次"
            message="通过检查项后点击「核算」生成第一个批次。"
          />
        </div>
      ) : (
        <ul className="divide-y">
          {runs.map((run) => (
            <li
              className="flex flex-col gap-2 px-5 py-3 sm:flex-row sm:items-center sm:justify-between"
              data-testid="calc-run-row"
              key={run.id}
            >
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge
                    variant={STATUS_VARIANT[run.status]}
                    data-testid="calc-run-status"
                  >
                    {PAYROLL_CALC_RUN_STATUS_LABELS[run.status]}
                  </Badge>
                  <span className="text-sm font-medium">
                    {PAYROLL_CALC_RUN_TRIGGER_LABELS[run.trigger]}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    {formatDateTimeShanghai(run.started_at)}
                    {run.finished_at
                      ? ` → ${formatDateTimeShanghai(run.finished_at)}`
                      : ""}
                  </span>
                </div>
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                  <span>操作人 {run.triggered_by_name ?? "—"}</span>
                  <span>输入版本 v{run.input_version}</span>
                  <span>员工 {run.summary?.employee_count ?? 0}</span>
                  <span>实发合计 {formatMoney(run.summary?.totals?.net)}</span>
                  {(run.summary?.negative_net_count ?? 0) > 0 && (
                    <span className="text-amber-600 dark:text-amber-400">
                      负实发 {run.summary?.negative_net_count}
                    </span>
                  )}
                </div>
                {run.status === "failed" && (
                  <p
                    className="text-sm text-destructive"
                    data-testid="calc-run-error"
                  >
                    {run.error_code ? `${run.error_code}：` : ""}
                    {run.error_message ?? "核算失败"}
                  </p>
                )}
              </div>
              <Button
                size="sm"
                variant="outline"
                onClick={() => setSelected(run)}
              >
                查看详情
              </Button>
            </li>
          ))}
        </ul>
      )}

      <Dialog
        open={selected !== null}
        onOpenChange={(open) => {
          if (!open) setSelected(null)
        }}
      >
        <DialogContent
          className="max-h-[90vh] overflow-y-auto sm:max-w-2xl"
          data-testid="calc-run-detail"
        >
          <DialogHeader>
            <DialogTitle>核算批次详情</DialogTitle>
            <DialogDescription>
              {selected
                ? `${PAYROLL_CALC_RUN_TRIGGER_LABELS[selected.trigger]} · ${
                    PAYROLL_CALC_RUN_STATUS_LABELS[selected.status]
                  } · ${formatDateTimeShanghai(selected.started_at)}`
                : ""}
            </DialogDescription>
          </DialogHeader>
          {selected && <RunDetail run={selected} />}
        </DialogContent>
      </Dialog>
    </section>
  )
}

function RunDetail({ run }: { run: PayrollCalcRunPublic }) {
  const summary = run.summary
  return (
    <div className="space-y-4 text-sm">
      <div className="grid grid-cols-2 gap-3">
        <Info label="操作人" value={run.triggered_by_name ?? "—"} />
        <Info label="输入版本" value={`v${run.input_version}`} />
        <Info label="开始" value={formatDateTimeShanghai(run.started_at)} />
        <Info label="结束" value={formatDateTimeShanghai(run.finished_at)} />
        <Info label="员工数" value={String(summary?.employee_count ?? 0)} />
        <Info label="结果数" value={String(summary?.result_count ?? 0)} />
        <Info label="实发合计" value={formatMoney(summary?.totals?.net)} />
        <Info label="负实发" value={String(summary?.negative_net_count ?? 0)} />
      </div>

      {run.error_code && (
        <div className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2">
          <div className="font-medium">
            {run.error_code}：{run.error_message ?? "核算失败"}
          </div>
        </div>
      )}

      <PayrollRunIssues
        testId="run"
        violations={summary?.violations}
        formulaErrors={summary?.formula_errors}
        blockers={summary?.blockers}
        violationCount={summary?.violation_count}
        formulaErrorCount={summary?.formula_error_count}
        blockerCount={summary?.blocker_count}
      />

      {(summary?.warnings?.length ?? 0) > 0 && (
        <section data-testid="run-warnings">
          <h3 className="mb-1 font-semibold">
            警告（{summary?.warning_count ?? 0}）
          </h3>
          <ul className="space-y-1 text-muted-foreground">
            {(summary?.warnings ?? []).map((warning, index) => {
              const message =
                typeof warning.message === "string" ? warning.message : ""
              return <li key={`warning-${index}`}>{message}</li>
            })}
          </ul>
        </section>
      )}
    </div>
  )
}

function Info({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-muted-foreground">{label}</div>
      <div className="font-medium">{value}</div>
    </div>
  )
}
