import { useMutation, useQueryClient } from "@tanstack/react-query"

import {
  PayrollPositionConfigsService,
  type PositionConfigPublic,
} from "@/client"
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
import useCustomToast from "@/hooks/useCustomToast"
import { getRequestErrorMessage } from "@/lib/api-error"
import { invalidatePositionConfigQueries } from "./queries"

interface DeleteAssemblyDialogProps {
  position: PositionConfigPublic | null
  onOpenChange: (open: boolean) => void
  onDeleted: (position: PositionConfigPublic) => void
}

/** Remove the assembly only; revisions and payroll history stay unchanged. */
export function DeleteAssemblyDialog({
  position,
  onOpenChange,
  onDeleted,
}: DeleteAssemblyDialogProps) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const mutation = useMutation({
    mutationFn: (positionId: string) =>
      PayrollPositionConfigsService.deletePositionConfig({
        path: { position_id: positionId },
      }),
    onSuccess: () => {
      showSuccessToast("岗位薪资装配已删除；历史修订与薪资结果保留")
      if (position) onDeleted(position)
      onOpenChange(false)
    },
    onError: (error) => {
      showErrorToast(getRequestErrorMessage(error))
      onOpenChange(false)
      invalidatePositionConfigQueries(queryClient)
    },
    onSettled: () => {
      invalidatePositionConfigQueries(queryClient)
    },
  })

  return (
    <Dialog open={position !== null} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>删除岗位薪资装配</DialogTitle>
          <DialogDescription>
            将删除「{position?.position_code} {position?.position_name}
            」的薪资装配。只删除装配本身，历史薪资结果、归属快照与配置修订保持不变；
            该岗位会变为未装配，薪资核算将被阻断。确定要继续吗？
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button
            variant="outline"
            disabled={mutation.isPending}
            onClick={() => onOpenChange(false)}
          >
            取消
          </Button>
          <LoadingButton
            variant="destructive"
            loading={mutation.isPending}
            onClick={() => {
              if (position) mutation.mutate(position.position_id)
            }}
          >
            删除装配
          </LoadingButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
