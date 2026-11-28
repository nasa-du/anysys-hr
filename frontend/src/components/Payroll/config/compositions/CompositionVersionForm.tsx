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
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form"
import { LoadingButton } from "@/components/ui/loading-button"
import { Textarea } from "@/components/ui/textarea"
import useCustomToast from "@/hooks/useCustomToast"
import {
  getErrorDetail,
  getFieldErrors,
  getRequestErrorMessage,
} from "@/lib/api-error"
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
  toCents,
} from "./composition-money"
import { invalidateCompositionQueries } from "./queries"

const schema = compositionFormSchema(false)

function amountValue(value: string): string {
  const cents = toCents(value)
  return cents === null ? "0.00" : centsToInput(cents)
}

function valuesFrom(composition: CompositionPublic): CompositionFormValues {
  const version = composition.current_version
  return {
    comp_code: composition.comp_code,
    comp_name: composition.comp_name,
    note: composition.note ?? "",
    change_note: "",
    base_salary: amountValue(version.base_salary),
    hightemp_subsidy: amountValue(version.hightemp_subsidy),
    performance_salary: amountValue(version.performance_salary),
    overtime_pay: amountValue(version.overtime_pay),
    confidentiality_allowance: amountValue(version.confidentiality_allowance),
    social_subsidy: amountValue(version.social_subsidy),
    noncompete_subsidy: amountValue(version.noncompete_subsidy),
  }
}

function normalizeAmount(value: string): string {
  const trimmed = value.trim()
  return trimmed === "" ? "0.00" : trimmed
}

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

interface CompositionVersionFormProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  composition: CompositionPublic | null
  onCreated: () => void
}

export function CompositionVersionForm({
  open,
  onOpenChange,
  composition,
  onCreated,
}: CompositionVersionFormProps) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const form = useForm<CompositionFormValues>({
    resolver: zodResolver(schema),
    mode: "onBlur",
    criteriaMode: "all",
    defaultValues: composition ? valuesFrom(composition) : EMPTY_VALUES,
  })

  useEffect(() => {
    if (open) form.reset(composition ? valuesFrom(composition) : EMPTY_VALUES)
  }, [composition, form, open])

  const mutation = useMutation({
    mutationFn: async (data: CompositionFormValues) => {
      if (!composition) throw new Error("未选择薪资构成")
      const amounts = Object.fromEntries(
        COMPOSITION_AMOUNT_KEYS.map((key) => [key, normalizeAmount(data[key])]),
      ) as Record<CompositionAmountKey, string>
      const response =
        await PayrollCompositionsService.createCompositionVersion({
          path: { comp_id: composition.id },
          body: {
            ...amounts,
            total_package: centsToInput(sumCents(data)),
            base_version_no: composition.current_version.version_no,
            change_note:
              data.change_note.trim() === "" ? null : data.change_note.trim(),
          },
        })
      return response.data
    },
    onSuccess: (version) => {
      showSuccessToast(`已创建版本 v${version.version_no}；未来核算使用新版本`)
      onOpenChange(false)
      onCreated()
    },
    onError: (error) => {
      const detail = getErrorDetail(error)
      if (detail?.code === "composition_version_conflict") {
        onOpenChange(false)
        showErrorToast(detail.message)
        invalidateCompositionQueries(queryClient)
        return
      }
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
      title={composition ? `新建版本 · ${composition.comp_name}` : "新建版本"}
      description={
        composition
          ? `当前 v${composition.current_version.version_no}；保存后生成新版本，旧版本永久保留。`
          : "保存后生成新的不可变金额版本。"
      }
    >
      <Form {...form}>
        <form
          onSubmit={form.handleSubmit((data) => mutation.mutate(data))}
          className="space-y-5"
        >
          <CompositionAmountFields />

          <FormField
            control={form.control}
            name="change_note"
            render={({ field }) => (
              <FormItem>
                <FormLabel>版本备注</FormLabel>
                <FormControl>
                  <Textarea
                    placeholder="说明本次调整原因（可选）"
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
            <LoadingButton
              type="submit"
              loading={mutation.isPending}
              disabled={composition === null}
            >
              创建版本
            </LoadingButton>
          </div>
        </form>
      </Form>
    </FormDrawer>
  )
}
