import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useEffect } from "react"
import { useForm } from "react-hook-form"

import { type CompositionPublic, PayrollCompositionsService } from "@/client"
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
import { Textarea } from "@/components/ui/textarea"
import useCustomToast from "@/hooks/useCustomToast"
import { getFieldErrors, getRequestErrorMessage } from "@/lib/api-error"
import { CompositionAmountFields } from "./CompositionAmountFields"
import {
  type CompositionFormValues,
  compositionFormSchema,
} from "./composition-form-schema"
import {
  COMPOSITION_AMOUNT_KEYS,
  type CompositionAmountKey,
  centsToInput,
  sumCents,
} from "./composition-money"
import { invalidateCompositionQueries } from "./queries"

const schema = compositionFormSchema(true)

const EMPTY_VALUES: CompositionFormValues = {
  comp_code: "",
  comp_name: "",
  note: "",
  change_note: "",
  base_salary: "0.00",
  hightemp_subsidy: "0.00",
  performance_salary: "0.00",
  overtime_pay: "0.00",
  confidentiality_allowance: "0.00",
  social_subsidy: "0.00",
  noncompete_subsidy: "0.00",
}

function normalizeAmount(value: string): string {
  const trimmed = value.trim()
  return trimmed === "" ? "0.00" : trimmed
}

interface CompositionCreateFormProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  companyId: string
  onCreated: (composition: CompositionPublic) => void
}

export function CompositionCreateForm({
  open,
  onOpenChange,
  companyId,
  onCreated,
}: CompositionCreateFormProps) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const form = useForm<CompositionFormValues>({
    resolver: zodResolver(schema),
    mode: "onBlur",
    criteriaMode: "all",
    defaultValues: EMPTY_VALUES,
  })

  useEffect(() => {
    if (open) form.reset(EMPTY_VALUES)
  }, [form, open])

  const mutation = useMutation({
    mutationFn: async (data: CompositionFormValues) => {
      const amounts = Object.fromEntries(
        COMPOSITION_AMOUNT_KEYS.map((key) => [key, normalizeAmount(data[key])]),
      ) as Record<CompositionAmountKey, string>
      const response = await PayrollCompositionsService.createComposition({
        body: {
          company_id: companyId,
          comp_code: data.comp_code,
          comp_name: data.comp_name.trim(),
          note: data.note.trim() === "" ? null : data.note.trim(),
          is_active: true,
          ...amounts,
          total_package: centsToInput(sumCents(data)),
        },
      })
      return response.data
    },
    onSuccess: (composition) => {
      showSuccessToast("薪资构成已创建；版本 1 同时生成")
      onOpenChange(false)
      onCreated(composition)
    },
    onError: (error) => {
      const fieldErrors = getFieldErrors(error)
      let mapped = 0
      for (const [field, message] of Object.entries(fieldErrors)) {
        if (field in form.getValues()) {
          form.setError(field as keyof CompositionFormValues, { message })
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
    <FormDrawer
      open={open}
      onOpenChange={onOpenChange}
      title="新建薪资构成"
      description="创建稳定身份与不可变版本 1；编码在公司内唯一且创建后不可修改。"
    >
      <Form {...form}>
        <form
          onSubmit={form.handleSubmit((data) =>
            mutation.mutate({
              ...data,
              comp_code: data.comp_code.trim().toUpperCase(),
            }),
          )}
          className="space-y-5"
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField
              control={form.control}
              name="comp_code"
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
                  <FormDescription>
                    大写字母、数字、下划线或短横线，1–32 位
                  </FormDescription>
                  <FormMessage />
                </FormItem>
              )}
            />
            <FormField
              control={form.control}
              name="comp_name"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    名称 <span className="text-destructive">*</span>
                  </FormLabel>
                  <FormControl>
                    <Input placeholder="如 标准薪资构成" {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
          </div>

          <FormField
            control={form.control}
            name="note"
            render={({ field }) => (
              <FormItem>
                <FormLabel>备注</FormLabel>
                <FormControl>
                  <Textarea
                    placeholder="初始版本说明（可选）"
                    rows={2}
                    {...field}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          <CompositionAmountFields />

          <div className="flex justify-end gap-2 border-t pt-4">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
            >
              取消
            </Button>
            <LoadingButton type="submit" loading={mutation.isPending}>
              创建薪资构成
            </LoadingButton>
          </div>
        </form>
      </Form>
    </FormDrawer>
  )
}
