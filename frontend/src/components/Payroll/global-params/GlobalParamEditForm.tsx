import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useEffect } from "react"
import { useForm } from "react-hook-form"

import { type GlobalParamPublic, PayrollGlobalParamsService } from "@/client"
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
import {
  type GlobalEditValues,
  globalEditSchema,
  globalEditValuesFrom,
  jsonValueFromInput,
} from "./global-form"
import { invalidateGlobalQueries } from "./queries"

const EMPTY_VALUES: GlobalEditValues = {
  label: "",
  category: "",
  value_type: "number",
  number_value: "",
  json_text: "",
  note: "",
  is_active: true,
  change_note: "",
}

interface GlobalParamEditFormProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  param: GlobalParamPublic | null
  onUpdated: () => void
}

export function GlobalParamEditForm({
  open,
  onOpenChange,
  param,
  onUpdated,
}: GlobalParamEditFormProps) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const form = useForm<GlobalEditValues>({
    resolver: zodResolver(globalEditSchema),
    mode: "onBlur",
    defaultValues: param ? globalEditValuesFrom(param) : EMPTY_VALUES,
  })
  const valueType = form.watch("value_type")

  useEffect(() => {
    if (open) form.reset(param ? globalEditValuesFrom(param) : EMPTY_VALUES)
  }, [form, open, param])

  const mutation = useMutation({
    mutationFn: async (data: GlobalEditValues) => {
      if (!param) throw new Error("未选择全局参数")
      const response = await PayrollGlobalParamsService.updateGlobalParam({
        path: { param_id: param.id },
        body: {
          label: data.label.trim(),
          category: data.category.trim(),
          ...(data.value_type === "number"
            ? { numeric_value: data.number_value.trim() }
            : { json_value: jsonValueFromInput(data.json_text) }),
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
      showSuccessToast(updated.is_active ? "全局参数已更新" : "全局参数已停用")
      onOpenChange(false)
      onUpdated()
    },
    onError: (error) => {
      const detail = getErrorDetail(error)
      if (detail?.code === "config_revision_conflict") {
        onOpenChange(false)
        showErrorToast(detail.message)
        invalidateGlobalQueries(queryClient)
        return
      }
      if (applyServerFieldErrors(form, error) === 0) {
        showErrorToast(getRequestErrorMessage(error))
      }
    },
    onSettled: () => {
      invalidateGlobalQueries(queryClient)
    },
  })

  return (
    <FormDrawer
      open={open}
      onOpenChange={onOpenChange}
      title={param ? `编辑全局参数 · ${param.label}` : "编辑全局参数"}
      description="参数键与值类型不可修改；每次编辑追加修订并进入核算快照。"
    >
      <Form {...form}>
        <form
          onSubmit={form.handleSubmit((data) => mutation.mutate(data))}
          className="space-y-5"
        >
          <div className="grid grid-cols-2 gap-3 rounded-md border bg-muted/30 px-3 py-2 text-sm">
            <div>
              <p className="text-xs text-muted-foreground">参数键</p>
              <code className="font-medium">{param?.key ?? "—"}</code>
            </div>
            <div>
              <p className="text-xs text-muted-foreground">值类型</p>
              <p className="font-medium">
                {valueType === "number" ? "数值" : "JSON"}
              </p>
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <FormField
              control={form.control}
              name="label"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    显示名 <span className="text-destructive">*</span>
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
              name="category"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    分组 <span className="text-destructive">*</span>
                  </FormLabel>
                  <FormControl>
                    <Input {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
          </div>

          {valueType === "number" ? (
            <FormField
              control={form.control}
              name="number_value"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    数值 <span className="text-destructive">*</span>
                  </FormLabel>
                  <FormControl>
                    <Input
                      inputMode="decimal"
                      autoComplete="off"
                      data-testid="global-number-value"
                      {...field}
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
          ) : (
            <FormField
              control={form.control}
              name="json_text"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    JSON 值 <span className="text-destructive">*</span>
                  </FormLabel>
                  <FormControl>
                    <Textarea
                      rows={8}
                      data-testid="global-json-value"
                      {...field}
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
          )}

          <FormField
            control={form.control}
            name="note"
            render={({ field }) => (
              <FormItem>
                <FormLabel>备注</FormLabel>
                <FormControl>
                  <Input {...field} />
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
                    aria-label="全局参数启用状态"
                    data-testid="global-active-switch"
                    onCheckedChange={field.onChange}
                  />
                  <span className="text-sm text-muted-foreground">
                    {field.value ? "启用" : "停用"}
                  </span>
                </div>
                <FormDescription>
                  停用后数值参数不再进入公式目录；引用它的公式会在下次保存时失败。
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
  )
}
