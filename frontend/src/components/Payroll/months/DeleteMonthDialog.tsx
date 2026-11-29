import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { LoadingButton } from "@/components/ui/loading-button"

interface DeleteMonthDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  month: string
  loading: boolean
  onDelete: () => Promise<void>
}

/** Only an empty draft may be deleted; confirmation is required. */
export function PayrollDeleteMonthDialog({
  open,
  onOpenChange,
  month,
  loading,
  onDelete,
}: DeleteMonthDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="delete-month-dialog">
        <DialogHeader>
          <DialogTitle>删除草稿月份</DialogTitle>
          <DialogDescription>
            将删除 {month}{" "}
            的输入与失败核算批次。只有从未核算成功、没有发放快照、没有已生效导入批次的草稿月份可以删除。
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            onClick={() => onOpenChange(false)}
          >
            取消
          </Button>
          <LoadingButton
            type="button"
            variant="destructive"
            loading={loading}
            onClick={() => {
              void onDelete()
            }}
            data-testid="delete-month-submit"
          >
            删除草稿月份
          </LoadingButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
