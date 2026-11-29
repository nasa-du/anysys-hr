import { useState } from "react"

import type { ErrorDetail, RecalcAllPublic } from "@/client"
import { Button } from "@/components/ui/button"
import { useCompany } from "@/contexts/CompanyContext"
import { usePayrollMonth as usePayrollMonthContext } from "@/contexts/PayrollMonthContext"
import useCustomToast from "@/hooks/useCustomToast"
import { getErrorDetail, getRequestErrorMessage } from "@/lib/api-error"
import { ErrorState, LoadingState } from "../shared/StateViews"
import { PayrollActionError } from "./ActionError"
import { PayrollChecklistPanel } from "./Checklist"
import { PayrollDeleteMonthDialog } from "./DeleteMonthDialog"
import { PayrollEventList } from "./EventList"
import { PayrollMonthActions } from "./MonthActions"
import { PayrollMonthSummary } from "./MonthSummary"
import {
  useCalculatePayrollMonth,
  useConfirmPayrollMonth,
  useDeletePayrollMonth,
  usePayPayrollMonth,
  usePayrollCalcRuns,
  usePayrollChecklist,
  usePayrollMonth,
  usePayrollMonthEvents,
  usePayrollMonthSnapshots,
  useRecalculateAllPayrollMonths,
  useUnconfirmPayrollMonth,
  useUnlockPayrollMonth,
} from "./queries"
import { PayrollRecalcAllResult } from "./RecalcAllResult"
import { PayrollRunHistory } from "./RunHistory"
import { PayrollSnapshotList } from "./SnapshotList"
import { PayrollUnlockDialog } from "./UnlockDialog"

/** 核算与确认: checklist, actions, run history, events, and paid snapshots. */
export function CalcWorkspace() {
  const { selectedCompanyId } = useCompany()
  const { month } = usePayrollMonthContext()
  const companyId = selectedCompanyId ?? ""
  const { showErrorToast, showSuccessToast } = useCustomToast()

  const monthQuery = usePayrollMonth(companyId, month)
  const checklistQuery = usePayrollChecklist(companyId, month)
  const runsQuery = usePayrollCalcRuns(companyId, month)
  const eventsQuery = usePayrollMonthEvents(companyId, month)
  const snapshotsQuery = usePayrollMonthSnapshots(companyId, month)

  const calculate = useCalculatePayrollMonth(companyId, month)
  const confirm = useConfirmPayrollMonth(companyId, month)
  const unconfirm = useUnconfirmPayrollMonth(companyId, month)
  const pay = usePayPayrollMonth(companyId, month)
  const unlock = useUnlockPayrollMonth(companyId, month)
  const deleteMonth = useDeletePayrollMonth(companyId, month)
  const recalculateAll = useRecalculateAllPayrollMonths(companyId)
  const [actionError, setActionError] = useState<ErrorDetail | null>(null)
  const [unlockOpen, setUnlockOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [recalcResult, setRecalcResult] = useState<RecalcAllPublic | null>(null)

  if (!companyId) return null
  if (monthQuery.isLoading || checklistQuery.isLoading) {
    return <LoadingState rows={5} />
  }
  if (monthQuery.isError || checklistQuery.isError) {
    return (
      <ErrorState
        onRetry={() => {
          void monthQuery.refetch()
          void checklistQuery.refetch()
        }}
      />
    )
  }

  const current = monthQuery.data
  const checklist = checklistQuery.data
  if (!current || !checklist) return null

  const busy =
    calculate.isPending ||
    confirm.isPending ||
    unconfirm.isPending ||
    pay.isPending ||
    unlock.isPending ||
    deleteMonth.isPending ||
    recalculateAll.isPending

  const canDelete =
    current.exists &&
    current.status === "draft" &&
    current.latest_success_run === null &&
    !current.has_paid_snapshot &&
    current.active_batch === null

  const handleError = (error: unknown) => {
    setActionError(getErrorDetail(error))
    showErrorToast(getRequestErrorMessage(error))
  }

  const runAction = async (action: () => Promise<unknown>, message: string) => {
    setActionError(null)
    try {
      await action()
      showSuccessToast(message)
    } catch (error) {
      handleError(error)
    }
  }

  const handleRecalculateAll = async () => {
    setActionError(null)
    setRecalcResult(null)
    try {
      const result = await recalculateAll.mutateAsync()
      setRecalcResult(result)
      showSuccessToast(
        `全部重算完成：成功 ${result.recalculated_count}，跳过 ${result.skipped_count}，失败 ${result.failed_count}。`,
      )
    } catch (error) {
      handleError(error)
    }
  }

  const handleUnlock = async (reason: string) => {
    setActionError(null)
    try {
      await unlock.mutateAsync(reason)
      showSuccessToast("薪资月份已解锁。")
    } catch (error) {
      handleError(error)
      throw new Error(getRequestErrorMessage(error))
    }
  }

  const handleDelete = async () => {
    setActionError(null)
    try {
      await deleteMonth.mutateAsync()
      setDeleteOpen(false)
      showSuccessToast("草稿月份已删除。")
    } catch (error) {
      handleError(error)
    }
  }

  const historyError =
    runsQuery.isError || eventsQuery.isError || snapshotsQuery.isError

  return (
    <div className="flex flex-col gap-6" data-testid="calc-workspace">
      <PayrollMonthSummary month={current} />

      <PayrollMonthActions
        status={current.status}
        canCalculate={checklist.can_calculate}
        canConfirm={checklist.can_confirm}
        canPay={checklist.can_pay}
        canDelete={canDelete}
        busy={busy}
        calculating={calculate.isPending}
        confirming={confirm.isPending}
        unconfirming={unconfirm.isPending}
        paying={pay.isPending}
        recalculatingAll={recalculateAll.isPending}
        handlers={{
          calculate: (refreshAttendance) => {
            void runAction(
              () => calculate.mutateAsync(refreshAttendance),
              refreshAttendance ? "已刷新考勤并完成重算。" : "核算完成。",
            )
          },
          confirm: () => {
            void runAction(() => confirm.mutateAsync(), "薪资月份已确认。")
          },
          unconfirm: () => {
            void runAction(
              () => unconfirm.mutateAsync(),
              "已取消确认，月份回到已核算。",
            )
          },
          pay: () => {
            void runAction(
              () => pay.mutateAsync(),
              "薪资月份已发放并生成快照。",
            )
          },
          unlock: () => setUnlockOpen(true),
          recalculateAll: () => {
            void handleRecalculateAll()
          },
          deleteMonth: () => setDeleteOpen(true),
        }}
      />

      {actionError && <PayrollActionError error={actionError} />}
      {recalcResult && <PayrollRecalcAllResult result={recalcResult} />}

      <PayrollChecklistPanel checklist={checklist} />

      {historyError && (
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm"
          data-testid="history-error"
        >
          <span>部分核算历史加载失败。</span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              void runsQuery.refetch()
              void eventsQuery.refetch()
              void snapshotsQuery.refetch()
            }}
          >
            重试
          </Button>
        </div>
      )}

      {runsQuery.isLoading ? (
        <LoadingState rows={2} />
      ) : runsQuery.isError ? null : (
        <PayrollRunHistory runs={runsQuery.data?.data ?? []} />
      )}

      {eventsQuery.isLoading ? (
        <LoadingState rows={2} />
      ) : eventsQuery.isError ? null : (
        <PayrollEventList events={eventsQuery.data?.data ?? []} />
      )}

      {snapshotsQuery.isLoading ? (
        <LoadingState rows={2} />
      ) : snapshotsQuery.isError ? null : (
        <PayrollSnapshotList snapshots={snapshotsQuery.data?.data ?? []} />
      )}

      <PayrollUnlockDialog
        open={unlockOpen}
        onOpenChange={setUnlockOpen}
        loading={unlock.isPending}
        onUnlock={handleUnlock}
      />
      <PayrollDeleteMonthDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        month={month}
        loading={deleteMonth.isPending}
        onDelete={handleDelete}
      />
    </div>
  )
}
