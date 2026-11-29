import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"

import { type CalcSchemePublic, PayrollCalcSchemesService } from "@/client"
import { FormDrawer } from "@/components/BasicManagement/shared/FormDrawer"
import { StatusSwitch } from "@/components/BasicManagement/shared/StatusSwitch"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"
import useCustomToast from "@/hooks/useCustomToast"
import {
  getErrorDetail,
  getFieldErrors,
  getRequestErrorMessage,
} from "@/lib/api-error"
import { invalidateSchemeQueries } from "./queries"

interface CalcSchemeCreateFormProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  companyId: string
  onCreated: (scheme: CalcSchemePublic) => void
}

interface FormState {
  calcCode: string
  calcName: string
  isActive: boolean
  note: string
}

const EMPTY: FormState = {
  calcCode: "",
  calcName: "",
  isActive: true,
  note: "",
}

const CODE_PATTERN = /^[A-Z0-9_-]{1,32}$/

export function CalcSchemeCreateForm({
  open,
  onOpenChange,
  companyId,
  onCreated,
}: CalcSchemeCreateFormProps) {
  const [form, setForm] = useState<FormState>(EMPTY)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  useEffect(() => {
    if (open) {
      setForm(EMPTY)
      setErrors({})
    }
  }, [open])

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((current) => ({ ...current, [key]: value }))

  const mutation = useMutation({
    mutationFn: async () => {
      const nextErrors: Record<string, string> = {}
      if (!CODE_PATTERN.test(form.calcCode.trim())) {
        nextErrors.calc_code = "使用大写字母、数字、下划线或连字符"
      }
      if (!form.calcName.trim()) nextErrors.calc_name = "请输入方案名称"
      if (Object.keys(nextErrors).length > 0) {
        setErrors(nextErrors)
        return null
      }
      const response = await PayrollCalcSchemesService.createCalcScheme({
        body: {
          company_id: companyId,
          calc_code: form.calcCode.trim(),
          calc_name: form.calcName.trim(),
          is_active: form.isActive,
          note: form.note.trim() === "" ? null : form.note.trim(),
        },
      })
      return response.data
    },
    onSuccess: (scheme) => {
      if (!scheme) return
      showSuccessToast("计算方案已创建；默认使用全部系统公式")
      onOpenChange(false)
      onCreated(scheme)
    },
    onError: (error) => {
      const fieldErrors = getFieldErrors(error)
      setErrors(fieldErrors)
      if (Object.keys(fieldErrors).length === 0) {
        const detail = getErrorDetail(error)
        showErrorToast(detail?.message ?? getRequestErrorMessage(error))
      }
    },
    onSettled: () => {
      invalidateSchemeQueries(queryClient)
    },
  })

  return (
    <FormDrawer
      open={open}
      onOpenChange={onOpenChange}
      title="新增计算方案"
      description="方案只包含公式覆盖；编码保存后不可修改。"
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          mutation.mutate()
        }}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor="new-scheme-code">
              方案编码 <span className="text-destructive">*</span>
            </Label>
            <Input
              id="new-scheme-code"
              placeholder="如 STD"
              autoComplete="off"
              value={form.calcCode}
              onChange={(event) =>
                set("calcCode", event.target.value.toUpperCase())
              }
            />
            {errors.calc_code && (
              <p className="text-xs text-destructive">{errors.calc_code}</p>
            )}
          </div>
          <div className="space-y-1">
            <Label htmlFor="new-scheme-name">
              方案名称 <span className="text-destructive">*</span>
            </Label>
            <Input
              id="new-scheme-name"
              placeholder="如 标准计算方案"
              value={form.calcName}
              onChange={(event) => set("calcName", event.target.value)}
            />
            {errors.calc_name && (
              <p className="text-xs text-destructive">{errors.calc_name}</p>
            )}
          </div>
        </div>

        <div className="space-y-1">
          <Label htmlFor="new-scheme-note">备注</Label>
          <Input
            id="new-scheme-note"
            placeholder="用途说明（可选）"
            value={form.note}
            onChange={(event) => set("note", event.target.value)}
          />
        </div>

        <div className="space-y-1">
          <Label>启用状态</Label>
          <div className="flex items-center gap-2">
            <StatusSwitch
              checked={form.isActive}
              aria-label="计算方案启用状态"
              onCheckedChange={(checked) => set("isActive", checked)}
            />
            <span className="text-sm text-muted-foreground">
              {form.isActive ? "启用" : "停用"}
            </span>
          </div>
        </div>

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
            data-testid="scheme-create-submit"
          >
            新增方案
          </LoadingButton>
        </div>
      </form>
    </FormDrawer>
  )
}
