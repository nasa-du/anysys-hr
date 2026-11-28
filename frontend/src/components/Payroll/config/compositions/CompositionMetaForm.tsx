import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"
import { useForm } from "react-hook-form"
import { z } from "zod"

import {
  type CompositionPublic,
  type ErrorDetail,
  PayrollCompositionsService,
} from "@/client"
import { DeleteBlockedDialog } from "@/components/BasicManagement/shared/DeleteBlockedDialog"
import { FormDrawer } from "@/components/BasicManagement/shared/FormDrawer"
import { StatusSwitch } from "@/components/BasicManagement/shared/StatusSwitch"
import { Button } from "@/components/ui/button"
import {
  Form,
  FormControl,
  FormDescription,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form"
import { Input } from "@/components/ui/input"
import { LoadingButton } from "@/components/ui/loading-button"
import { Textarea } from "@/components/ui/textarea"
import useCustomToast from "@/hooks/useCustomToast"
import {
  getErrorDetail,
  getFieldErrors,
  getRequestErrorMessage,
} from "@/lib/api-error"
import { invalidateCompositionQueries } from "./queries"

const schema = z.object({
  comp_name: z
    .string()
    .min(1, "请输入薪资构成名称")
    .max(100, "名称不能超过 100 个字符"),
  note: z.string().max(500, "备注不能超过 500 个字符"),
  is_active: z.boolean(),
  change_note: z.string().max(500, "修订说明不能超过 500 个字符"),
})

type MetaValues = z.infer<typeof schema>

function valuesFrom(composition: CompositionPublic): MetaValues {
  return {
    comp_name: composition.comp_name,
    note: composition.note ?? "",
    is_active: composition.is_active,
    change_note: "",
  }
}

const EMPTY_VALUES: MetaValues = {
  comp_name: "",
  note: "",
  is_active: true,
  change_note: "",
}

interface CompositionMetaFormProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  composition: CompositionPublic | null
  onUpdated: () => void
}

export function CompositionMetaForm({
  open,
  onOpenChange,
  composition,
  onUpdated,
}: CompositionMetaFormProps) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [blocked, setBlocked] = useState<ErrorDetail | null>(null)
  const form = useForm<MetaValues>({
    resolver: zodResolver(schema),
    mode: "onBlur",
    defaultValues: composition ? valuesFrom(composition) : EMPTY_VALUES,
  })

  useEffect(() => {
    if (open) form.reset(composition ? valuesFrom(composition) : EMPTY_VALUES)
  }, [composition, form, open])

  const mutation = useMutation({
    mutationFn: async (data: MetaValues) => {
      if (!composition) throw new Error("未选择薪资构成")
      const response = await PayrollCompositionsService.updateComposition({
        path: { comp_id: composition.id },
        body: {
          comp_name: data.comp_name.trim(),
          note: data.note.trim() === "" ? null : data.note.trim(),
          is_active: data.is_active,
          base_revision_no: composition.revision_no,
          change_note:
            data.change_note.trim() === "" ? null : data.change_note.trim(),
        },
      })
      return response.data
    },
    onSuccess: (updated) => {
      showSuccessToast(
        updated.is_active ? "薪资构成信息已更新" : "薪资构成已停用",
      )
      onOpenChange(false)
      onUpdated()
    },
    onError: (error) => {
      const detail = getErrorDetail(error)
      if (detail?.code === "deactivate_blocked") {
        form.setValue("is_active", true)
        setBlocked(detail)
        return
      }
      if (detail?.code === "config_revision_conflict") {
        onOpenChange(false)
        showErrorToast(detail.message)
        invalidateCompositionQueries(queryClient)
        return
      }
      const fieldErrors = getFieldErrors(error)
      let mapped = 0
      for (const [field, message] of Object.entries(fieldErrors)) {
        if (field in form.getValues()) {
          form.setError(field as keyof MetaValues, { message })
          mapped += 1
        }
      }
      if (mapped === 0) showErrorToast(getRequestErrorMessage(error))
    },
    onSettled: () => {
      invalidateCompositionQueries(queryClient)
    },
  })

  return (
    <>
      <FormDrawer
        open={open}
        onOpenChange={onOpenChange}
        title="编辑薪资构成信息"
        description="名称、备注与启用状态写入配置修订；金额只能通过新建版本修改。"
      >
        <Form {...form}>
          <form
            onSubmit={form.handleSubmit((data) => mutation.mutate(data))}
            className="space-y-5"
          >
            <FormField
              control={form.control}
              name="comp_name"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    名称 <span className="text-destructive">*</span>
                  </FormLabel>
                  <FormControl>
                    <Input {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="note"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>备注</FormLabel>
                  <FormControl>
                    <Textarea rows={2} {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="is_active"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>启用状态</FormLabel>
                  <div className="flex items-center gap-3">
                    <StatusSwitch
                      checked={field.value}
                      aria-label="薪资构成启用状态"
                      data-testid="composition-active-switch"
                      onCheckedChange={field.onChange}
                    />
                    <span className="text-sm text-muted-foreground">
                      {field.value ? "启用" : "停用"}
                    </span>
                  </div>
                  <FormDescription>
                    被岗位引用时不能停用；停用不会删除任何版本或修订。
                  </FormDescription>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="change_note"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>修订说明</FormLabel>
                  <FormControl>
                    <Input placeholder="说明本次修订原因（可选）" {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <div className="flex justify-end gap-2 border-t pt-4">
              <Button
                type="button"
                variant="outline"
                onClick={() => onOpenChange(false)}
              >
                取消
              </Button>
              <LoadingButton type="submit" loading={mutation.isPending}>
                保存
              </LoadingButton>
            </div>
          </form>
        </Form>
      </FormDrawer>

      <DeleteBlockedDialog
        open={blocked !== null}
        onOpenChange={(value) => {
          if (!value) setBlocked(null)
        }}
        title="无法停用薪资构成"
        confirmLabel="无法停用"
        detail={blocked}
      />
    </>
  )
}
