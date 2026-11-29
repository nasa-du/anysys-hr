import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useEffect } from "react"
import { useForm } from "react-hook-form"

import { type GlobalParamPublic, PayrollGlobalParamsService } from "@/client"
import { FormDrawer } from "@/components/BasicManagement/shared/FormDrawer"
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import useCustomToast from "@/hooks/useCustomToast"
import { getRequestErrorMessage } from "@/lib/api-error"
import { applyServerFieldErrors } from "../shared/form-errors"
import {
  type GlobalCreateValues,
  globalCreateDefaults,
  globalCreateSchema,
  jsonValueFromInput,
} from "./global-form"
import { invalidateGlobalQueries } from "./queries"

interface GlobalParamCreateFormProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onCreated: (param: GlobalParamPublic) => void
}

export function GlobalParamCreateForm({
  open,
  onOpenChange,
  onCreated,
}: GlobalParamCreateFormProps) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const form = useForm<GlobalCreateValues>({
    resolver: zodResolver(globalCreateSchema),
    mode: "onBlur",
    criteriaMode: "all",
    defaultValues: globalCreateDefaults(),
  })
  const valueType = form.watch("value_type")

  useEffect(() => {
    if (open) form.reset(globalCreateDefaults())
  }, [form, open])

  const mutation = useMutation({
    mutationFn: async (data: GlobalCreateValues) => {
      const response = await PayrollGlobalParamsService.createGlobalParam({
        body: {
          key: data.key,
          label: data.label.trim(),
          category: data.category.trim(),
          value_type: data.value_type,
          ...(data.value_type === "number"
            ? { numeric_value: data.number_value.trim() }
            : { json_value: jsonValueFromInput(data.json_text) }),
          note: data.note.trim() === "" ? null : data.note.trim(),
        },
      })
      return response.data
    },
    onSuccess: (param) => {
      showSuccessToast(
        param.value_type === "number"
          ? "全局参数已新增；数值参数已进入公式参数面板"
          : "全局参数已新增",
      )
      onOpenChange(false)
      onCreated(param)
    },
    onError: (error) => {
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
      title="新增全局参数"
      description="系统级、全公司共享；参数键保存后不可修改，数值参数可被公式引用。"
    >
      <Form {...form}>
        <form
          onSubmit={form.handleSubmit((data) =>
            mutation.mutate({ ...data, key: data.key.trim() }),
          )}
          className="space-y-5"
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField
              control={form.control}
              name="key"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    参数键 <span className="text-destructive">*</span>
                  </FormLabel>
                  <FormControl>
                    <Input
                      placeholder="如 meal_standard"
                      autoComplete="off"
                      {...field}
                      onChange={(event) =>
                        field.onChange(event.target.value.toLowerCase())
                      }
                    />
                  </FormControl>
                  <FormDescription>
                    小写字母开头的 snake_case，保存后不可改
                  </FormDescription>
                  <FormMessage />
                </FormItem>
              )}
            />
            <FormField
              control={form.control}
              name="label"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    显示名 <span className="text-destructive">*</span>
                  </FormLabel>
                  <FormControl>
                    <Input placeholder="如 餐补标准" {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <FormField
              control={form.control}
              name="category"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    分组 <span className="text-destructive">*</span>
                  </FormLabel>
                  <FormControl>
                    <Input placeholder="如 tax / social / subsidy" {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            <FormField
              control={form.control}
              name="value_type"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>值类型</FormLabel>
                  <FormControl>
                    <Select
                      value={field.value}
                      onValueChange={(value) =>
                        field.onChange(value as "number" | "json")
                      }
                    >
                      <SelectTrigger aria-label="值类型">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="number">数值</SelectItem>
                        <SelectItem value="json">JSON</SelectItem>
                      </SelectContent>
                    </Select>
                  </FormControl>
                  <FormDescription>
                    数值参与公式，JSON 仅作配置参考
                  </FormDescription>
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
                      placeholder="如 300 或 0.23338"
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
                      rows={6}
                      placeholder='[{"key":"a","label":"甲档","amount":100}]'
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
                  <Input placeholder="用途与口径（可选）" {...field} />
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
              新增参数
            </LoadingButton>
          </div>
        </form>
      </Form>
    </FormDrawer>
  )
}
