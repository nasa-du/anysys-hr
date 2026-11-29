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

interface CalcSchemeEditFormProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  scheme: CalcSchemePublic | null
  onUpdated: () => void
}

interface FormState {
  calcName: string
  isActive: boolean
  note: string
  changeNote: string
}

function valuesFrom(scheme: CalcSchemePublic): FormState {
  return {
    calcName: scheme.calc_name,
    isActive: scheme.is_active,
    note: scheme.note ?? "",
    changeNote: "",
  }
}

const EMPTY: FormState = {
  calcName: "",
  isActive: true,
  note: "",
  changeNote: "",
}

export function CalcSchemeEditForm({
  open,
  onOpenChange,
  scheme,
  onUpdated,
}: CalcSchemeEditFormProps) {
  const [form, setForm] = useState<FormState>(EMPTY)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  useEffect(() => {
    if (open) {
      setForm(scheme ? valuesFrom(scheme) : EMPTY)
      setErrors({})
    }
  }, [open, scheme])

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((current) => ({ ...current, [key]: value }))

  const mutation = useMutation({
    mutationFn: async () => {
      if (!scheme) throw new Error("未选择计算方案")
      if (!form.calcName.trim()) {
        setErrors({ calc_name: "请输入方案名称" })
        return null
      }
      const response = await PayrollCalcSchemesService.updateCalcScheme({
        path: { scheme_id: scheme.id },
        body: {
          calc_name: form.calcName.trim(),
          is_active: form.isActive,
          note: form.note.trim() === "" ? null : form.note.trim(),
          base_revision_no: scheme.revision_no,
          change_note:
            form.changeNote.trim() === "" ? null : form.changeNote.trim(),
        },
      })
      return response.data
    },
    onSuccess: (updated) => {
      if (!updated) return
      showSuccessToast(updated.is_active ? "计算方案已更新" : "计算方案已停用")
      onOpenChange(false)
      onUpdated()
    },
    onError: (error) => {
      const detail = getErrorDetail(error)
      if (detail?.code === "config_revision_conflict") {
        onOpenChange(false)
        showErrorToast(detail.message)
        invalidateSchemeQueries(queryClient)
        return
      }
      const fieldErrors = getFieldErrors(error)
      setErrors(fieldErrors)
      if (Object.keys(fieldErrors).length === 0) {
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
      title={scheme ? `编辑计算方案 · ${scheme.calc_name}` : "编辑计算方案"}
      description="方案编码不可修改；公式覆盖在下方公式区单独保存。"
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          mutation.mutate()
        }}
      >
        <div className="rounded-md border bg-muted/30 px-3 py-2 text-sm">
          <p className="text-xs text-muted-foreground">方案编码</p>
          <code className="font-medium">{scheme?.calc_code ?? "—"}</code>
        </div>

        <div className="space-y-1">
          <Label htmlFor="edit-scheme-name">
            方案名称 <span className="text-destructive">*</span>
          </Label>
          <Input
            id="edit-scheme-name"
            value={form.calcName}
            onChange={(event) => set("calcName", event.target.value)}
          />
          {errors.calc_name && (
            <p className="text-xs text-destructive">{errors.calc_name}</p>
          )}
        </div>

        <div className="space-y-1">
          <Label htmlFor="edit-scheme-note">备注</Label>
          <Input
            id="edit-scheme-note"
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
              data-testid="scheme-active-switch"
              onCheckedChange={(checked) => set("isActive", checked)}
            />
            <span className="text-sm text-muted-foreground">
              {form.isActive ? "启用" : "停用"}
            </span>
          </div>
          <p className="text-xs text-muted-foreground">
            被岗位装配引用的方案不能停用。
          </p>
          {errors.is_active && (
            <p className="text-xs text-destructive">{errors.is_active}</p>
          )}
        </div>

        <div className="space-y-1">
          <Label htmlFor="edit-scheme-change-note">修订说明</Label>
          <Input
            id="edit-scheme-change-note"
            data-testid="scheme-edit-change-note"
            placeholder="说明本次修订原因（可选）"
            value={form.changeNote}
            onChange={(event) => set("changeNote", event.target.value)}
          />
        </div>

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
    </FormDrawer>
  )
}
