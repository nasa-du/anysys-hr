import { Button } from "@/components/ui/button"
import { LoadingButton } from "@/components/ui/loading-button"
import type { PayrollMonthStatus } from "@/lib/payroll-enums"

export interface PayrollMonthActionHandlers {
  calculate: (refreshAttendance: boolean) => void
  confirm: () => void
  unconfirm: () => void
  pay: () => void
  unlock: () => void
  recalculateAll: () => void
  deleteMonth: () => void
}

interface PayrollMonthActionsProps {
  status: PayrollMonthStatus
  canCalculate: boolean
  canConfirm: boolean
  canPay: boolean
  canDelete: boolean
  busy: boolean
  calculating: boolean
  confirming: boolean
  unconfirming: boolean
  paying: boolean
  recalculatingAll: boolean
  handlers: PayrollMonthActionHandlers
}

/** Calculate, confirm, pay, unlock, recalculate-all, and empty-draft delete. */
export function PayrollMonthActions({
  status,
  canCalculate,
  canConfirm,
  canPay,
  canDelete,
  busy,
  calculating,
  confirming,
  unconfirming,
  paying,
  recalculatingAll,
  handlers,
}: PayrollMonthActionsProps) {
  return (
    <div
      className="flex flex-wrap gap-2 rounded-lg border bg-card p-4"
      data-testid="calc-actions"
    >
      <LoadingButton
        type="button"
        loading={calculating}
        disabled={!canCalculate || busy}
        onClick={() => handlers.calculate(false)}
      >
        核算
      </LoadingButton>
      <LoadingButton
        type="button"
        variant="outline"
        loading={calculating}
        disabled={!canCalculate || busy}
        onClick={() => handlers.calculate(true)}
      >
        刷新考勤并重算
      </LoadingButton>
      <LoadingButton
        type="button"
        loading={confirming}
        disabled={!canConfirm || busy}
        onClick={handlers.confirm}
      >
        确认
      </LoadingButton>
      <LoadingButton
        type="button"
        variant="outline"
        loading={unconfirming}
        disabled={status !== "confirmed" || busy}
        onClick={handlers.unconfirm}
      >
        取消确认
      </LoadingButton>
      <LoadingButton
        type="button"
        loading={paying}
        disabled={!canPay || busy}
        onClick={handlers.pay}
      >
        发放
      </LoadingButton>
      <Button
        type="button"
        variant="outline"
        disabled={status !== "paid" || busy}
        onClick={handlers.unlock}
      >
        解锁
      </Button>
      <LoadingButton
        type="button"
        variant="outline"
        loading={recalculatingAll}
        disabled={busy}
        onClick={handlers.recalculateAll}
      >
        全部重算
      </LoadingButton>
      {canDelete && (
        <Button
          type="button"
          variant="ghost"
          disabled={busy}
          onClick={handlers.deleteMonth}
        >
          删除草稿月份
        </Button>
      )}
    </div>
  )
}
