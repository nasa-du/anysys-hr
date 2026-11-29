import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"
import { useForm } from "react-hook-form"

import {
  type ErrorDetail,
  PayrollWorkdayParamsService,
  type WorkdayParamPublic,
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
import { getErrorDetail, getRequestErrorMessage } from "@/lib/api-error"
import { applyServerFieldErrors } from "../shared/form-errors"
import { invalidateWorkdayQueries } from "./queries"
import { WorkdayNumericFields } from "./WorkdayNumericFields"
import {
  numericPayload,
  type WorkdayEditValues,
  workdayEditEmptyValues,
  workdayEditSchema,
  workdayEditValuesFrom,
} from "./workday-form"

interface WorkdayParamEditFormProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  param: WorkdayParamPublic | null
  onUpdated: () => void
}

export function WorkdayParamEditForm({
  open,
  onOpenChange,
  param,
  onUpdated,
}: WorkdayParamEditFormProps) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [blocked, setBlocked] = useState<ErrorDetail | null>(null)
  const form = useForm<WorkdayEditValues>({
    resolver: zodResolver(workdayEditSchema),
    mode: "onBlur",
    defaultValues: param
      ? workdayEditValuesFrom(param)
      : workdayEditEmptyValues(),
  })

  useEffect(() => {
    if (open)
      form.reset(
        param ? workdayEditValuesFrom(param) : workdayEditEmptyValues(),
      )
  }, [form, open, param])

  const mutation = useMutation({
    mutationFn: async (data: WorkdayEditValues) => {
      if (!param) throw new Error("未选择工作日参数")
      const response = await PayrollWorkdayParamsService.updateWorkdayParam({
        path: { param_id: param.id },
        body: {
          workday_name: data.workday_name.trim(),
          ...numericPayload(data),
          min_wage_note:
            data.min_wage_note.trim() === "" ? null : data.min_wage_note.trim(),
          note: data.note.trim() === "" ? null : data.note.trim(),
          is_active: data.is_active,
          base_revision_no: param.revision_no,
          change_note:
            data.change_note.trim() === "" ? null : data.change_note.trim(),
        },
      })
      return response.data
    },
    onSuccess: (updated) => {
      showSuccessToast(
        updated.is_active ? "工作日参数已更新" : "工作日参数已停用",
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
        invalidateWorkdayQueries(queryClient)
        return
      }
      if (applyServerFieldErrors(form, error) === 0) {
        showErrorToast(getRequestErrorMessage(error))
      }
    },
    onSettled: () => {
      invalidateWorkdayQueries(queryClient)
    },
  })

  return (
    <>
      <FormDrawer
        open={open}
        onOpenChange={onOpenChange}
        title={
          param ? `编辑工作日参数 · ${param.workday_name}` : "编辑工作日参数"
        }
        description="修改会追加配置修订；被岗位引用时不能停用，历史结果不会改写。"
      >
        <Form {...form}>
          <form
            onSubmit={form.handleSubmit((data) => mutation.mutate(data))}
            className="space-y-5"
          >
            <FormField
              control={form.control}
              name="workday_name"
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

            <WorkdayNumericFields />

            <FormField
              control={form.control}
              name="min_wage_note"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>最低工资说明</FormLabel>
                  <FormControl>
                    <Input
                      placeholder="地区与执行日期说明（可选，仅供说明）"
                      {...field}
                    />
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
                      aria-label="工作日参数启用状态"
                      data-testid="workday-active-switch"
                      onCheckedChange={field.onChange}
                    />
                    <span className="text-sm text-muted-foreground">
                      {field.value ? "启用" : "停用"}
                    </span>
                  </div>
                  <FormDescription>
                    被岗位装配引用时不能停用；停用不会删除任何修订。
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
        title="无法停用工作日参数"
        confirmLabel="无法停用"
        detail={blocked}
      />
    </>
  )
}
