import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useEffect } from "react"
import { useForm } from "react-hook-form"

import { PayrollWorkdayParamsService, type WorkdayParamPublic } from "@/client"
import { FormDrawer } from "@/components/BasicManagement/shared/FormDrawer"
import { Button } from "@/components/ui/button"
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form"
import { Input } from "@/components/ui/input"
import { LoadingButton } from "@/components/ui/loading-button"
import { Textarea } from "@/components/ui/textarea"
import useCustomToast from "@/hooks/useCustomToast"
import { getRequestErrorMessage } from "@/lib/api-error"
import { applyServerFieldErrors } from "../shared/form-errors"
import { invalidateWorkdayQueries } from "./queries"
import { WorkdayNumericFields } from "./WorkdayNumericFields"
import {
  numericPayload,
  type WorkdayCreateValues,
  workdayCreateDefaults,
  workdayCreateSchema,
} from "./workday-form"

interface WorkdayParamCreateFormProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  companyId: string
  onCreated: (param: WorkdayParamPublic) => void
}

export function WorkdayParamCreateForm({
  open,
  onOpenChange,
  companyId,
  onCreated,
}: WorkdayParamCreateFormProps) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const form = useForm<WorkdayCreateValues>({
    resolver: zodResolver(workdayCreateSchema),
    mode: "onBlur",
    criteriaMode: "all",
    defaultValues: workdayCreateDefaults(),
  })

  useEffect(() => {
    if (open) form.reset(workdayCreateDefaults())
  }, [form, open])

  const mutation = useMutation({
    mutationFn: async (data: WorkdayCreateValues) => {
      const response = await PayrollWorkdayParamsService.createWorkdayParam({
        body: {
          company_id: companyId,
          workday_code: data.workday_code,
          workday_name: data.workday_name.trim(),
          ...numericPayload(data),
          min_wage_note:
            data.min_wage_note.trim() === "" ? null : data.min_wage_note.trim(),
          note: data.note.trim() === "" ? null : data.note.trim(),
          is_active: true,
        },
      })
      return response.data
    },
    onSuccess: (param) => {
      showSuccessToast("工作日参数集已创建；修订 r1 同时生成")
      onOpenChange(false)
      onCreated(param)
    },
    onError: (error) => {
      if (applyServerFieldErrors(form, error) === 0) {
        showErrorToast(getRequestErrorMessage(error))
      }
    },
    onSettled: () => {
      invalidateWorkdayQueries(queryClient)
    },
  })

  return (
    <FormDrawer
      open={open}
      onOpenChange={onOpenChange}
      title="新建工作日参数集"
      description="计薪天数、工时、加班倍数与最低工资；修改会追加修订，引用中的参数不能停用。"
    >
      <Form {...form}>
        <form
          onSubmit={form.handleSubmit((data) =>
            mutation.mutate({
              ...data,
              workday_code: data.workday_code.trim().toUpperCase(),
            }),
          )}
          className="space-y-5"
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField
              control={form.control}
              name="workday_code"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    编码 <span className="text-destructive">*</span>
                  </FormLabel>
                  <FormControl>
                    <Input
                      placeholder="如 STD"
                      className="uppercase"
                      autoComplete="off"
                      {...field}
                      onChange={(event) =>
                        field.onChange(event.target.value.toUpperCase())
                      }
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            <FormField
              control={form.control}
              name="workday_name"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    名称 <span className="text-destructive">*</span>
                  </FormLabel>
                  <FormControl>
                    <Input placeholder="如 标准工时" {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
          </div>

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
                  <Textarea
                    placeholder="用途说明（可选）"
                    rows={2}
                    {...field}
                  />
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
              创建工作日参数
            </LoadingButton>
          </div>
        </form>
      </Form>
    </FormDrawer>
  )
}
