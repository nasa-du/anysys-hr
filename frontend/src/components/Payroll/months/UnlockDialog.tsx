import { zodResolver } from "@hookform/resolvers/zod"
import { useEffect, useState } from "react"
import { useForm } from "react-hook-form"
import { z } from "zod"

import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form"
import { LoadingButton } from "@/components/ui/loading-button"
import { Textarea } from "@/components/ui/textarea"
import { getErrorMessage } from "@/lib/api-error"

interface UnlockDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  loading: boolean
  onUnlock: (reason: string) => Promise<void>
}

const unlockSchema = z.object({
  reason: z
    .string()
    .refine((value) => value.trim() !== "", "请填写解锁原因")
    .refine(
      (value) => value.trim().length <= 500,
      "解锁原因不能超过 500 个字符",
    ),
})

type UnlockFormData = z.infer<typeof unlockSchema>

/** Paid months require a reason to unlock; snapshots stay untouched. */
export function PayrollUnlockDialog({
  open,
  onOpenChange,
  loading,
  onUnlock,
}: UnlockDialogProps) {
  const [serverError, setServerError] = useState<string | null>(null)
  const form = useForm<UnlockFormData>({
    resolver: zodResolver(unlockSchema),
    mode: "onBlur",
    defaultValues: { reason: "" },
  })

  useEffect(() => {
    if (open) {
      form.reset({ reason: "" })
      setServerError(null)
    }
  }, [open, form])

  const submit = async (data: UnlockFormData) => {
    setServerError(null)
    try {
      await onUnlock(data.reason.trim())
      onOpenChange(false)
    } catch (error) {
      setServerError(getErrorMessage(error))
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="unlock-dialog">
        <DialogHeader>
          <DialogTitle>解锁已发放月份</DialogTitle>
          <DialogDescription>
            解锁后月份回到「已确认」，已发放快照会保留。如需修改金额，请继续取消确认并重新核算。
          </DialogDescription>
        </DialogHeader>
        <Form {...form}>
          <form
            className="space-y-4"
            onSubmit={form.handleSubmit((data) => {
              void submit(data)
            })}
          >
            <FormField
              control={form.control}
              name="reason"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>解锁原因</FormLabel>
                  <FormControl>
                    <Textarea
                      {...field}
                      data-testid="unlock-reason"
                      maxLength={500}
                      placeholder="例如：补发调整"
                      rows={3}
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            {serverError && (
              <Alert variant="destructive" data-testid="unlock-error">
                <AlertDescription>{serverError}</AlertDescription>
              </Alert>
            )}
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => onOpenChange(false)}
              >
                取消
              </Button>
              <LoadingButton
                type="submit"
                loading={loading}
                data-testid="unlock-submit"
              >
                确认解锁
              </LoadingButton>
            </DialogFooter>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  )
}
