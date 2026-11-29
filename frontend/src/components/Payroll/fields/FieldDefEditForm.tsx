import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"

import { type FieldDefPublic, PayrollFieldDefsService } from "@/client"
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
import { SALARY_FIELD_CALC_MODE_LABELS } from "@/lib/payroll-enums"
import { invalidateFieldQueries } from "./queries"

interface FieldDefEditFormProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  field: FieldDefPublic | null
  onUpdated: () => void
}

interface FormState {
  label: string
  fixedValue: string
  displayOrder: string
  visible: boolean
  isActive: boolean
  note: string
  changeNote: string
}

function valuesFrom(field: FieldDefPublic): FormState {
  return {
    label: field.label,
    fixedValue: field.fixed_value ?? "",
    displayOrder: String(field.display_order),
    visible: field.visible,
    isActive: field.is_active,
    note: field.note ?? "",
    changeNote: "",
  }
}

const EMPTY: FormState = {
  label: "",
  fixedValue: "",
  displayOrder: "",
  visible: true,
  isActive: true,
  note: "",
  changeNote: "",
}

/** Edit the non-identity field metadata; formula defaults use the detail card. */
export function FieldDefEditForm({
  open,
  onOpenChange,
  field,
  onUpdated,
}: FieldDefEditFormProps) {
  const [form, setForm] = useState<FormState>(EMPTY)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  useEffect(() => {
    if (open) {
      setForm(field ? valuesFrom(field) : EMPTY)
      setErrors({})
    }
  }, [field, open])

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((current) => ({ ...current, [key]: value }))

  const mutation = useMutation({
    mutationFn: async () => {
      if (!field) throw new Error("未选择字段")
      const nextErrors: Record<string, string> = {}
      if (!form.label.trim()) nextErrors.label = "请输入字段名"
      if (field.calc_mode === "fixed" && !form.fixedValue.trim()) {
        nextErrors.fixed_value = "请输入固定金额"
      }
      if (!/^\d+$/.test(form.displayOrder.trim())) {
        nextErrors.display_order = "请输入非负整数"
      }
      if (Object.keys(nextErrors).length > 0) {
        setErrors(nextErrors)
        return null
      }
      const response = await PayrollFieldDefsService.updateFieldDef({
        path: { field_def_id: field.id },
        body: {
          label: form.label.trim(),
          display_order: Number(form.displayOrder || field.display_order),
          visible: form.visible,
          note: form.note.trim() === "" ? null : form.note.trim(),
          ...(field.is_system ? {} : { is_active: form.isActive }),
          ...(field.calc_mode === "fixed"
            ? { fixed_value: form.fixedValue.trim() }
            : {}),
          base_revision_no: field.revision_no,
          change_note:
            form.changeNote.trim() === "" ? null : form.changeNote.trim(),
        },
      })
      return response.data
    },
    onSuccess: (updated) => {
      if (!updated) return
      showSuccessToast(updated.is_active ? "字段已更新" : "字段已停用")
      onOpenChange(false)
      onUpdated()
    },
    onError: (error) => {
      const detail = getErrorDetail(error)
      if (detail?.code === "config_revision_conflict") {
        onOpenChange(false)
        showErrorToast(detail.message)
        invalidateFieldQueries(queryClient)
        return
      }
      const fieldErrors = getFieldErrors(error)
      setErrors(fieldErrors)
      if (Object.keys(fieldErrors).length === 0) {
        showErrorToast(getRequestErrorMessage(error))
      }
    },
    onSettled: () => {
      invalidateFieldQueries(queryClient)
    },
  })

  return (
    <FormDrawer
      open={open}
      onOpenChange={onOpenChange}
      title={field ? `编辑字段 · ${field.label}` : "编辑字段"}
      description="字段键、类别、计算方式与来源键不可修改；每次保存追加修订。"
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          mutation.mutate()
        }}
      >
        <div className="grid grid-cols-2 gap-3 rounded-md border bg-muted/30 px-3 py-2 text-sm">
          <div>
            <p className="text-xs text-muted-foreground">字段键</p>
            <code className="font-medium">{field?.field_key ?? "—"}</code>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">计算方式</p>
            <p className="font-medium">
              {field ? SALARY_FIELD_CALC_MODE_LABELS[field.calc_mode] : "—"}
            </p>
          </div>
        </div>

        <div className="space-y-1">
          <Label htmlFor="edit-field-label">
            字段名 <span className="text-destructive">*</span>
          </Label>
          <Input
            id="edit-field-label"
            value={form.label}
            onChange={(event) => set("label", event.target.value)}
          />
          {errors.label && (
            <p className="text-xs text-destructive">{errors.label}</p>
          )}
        </div>

        {field?.calc_mode === "fixed" && (
          <div className="space-y-1">
            <Label htmlFor="edit-field-fixed">固定金额</Label>
            <Input
              id="edit-field-fixed"
              inputMode="decimal"
              value={form.fixedValue}
              onChange={(event) => set("fixedValue", event.target.value)}
            />
            {errors.fixed_value && (
              <p className="text-xs text-destructive">{errors.fixed_value}</p>
            )}
          </div>
        )}

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor="edit-field-order">显示顺序</Label>
            <Input
              id="edit-field-order"
              inputMode="numeric"
              value={form.displayOrder}
              onChange={(event) => set("displayOrder", event.target.value)}
            />
            {errors.display_order && (
              <p className="text-xs text-destructive">{errors.display_order}</p>
            )}
          </div>
          <div className="space-y-1">
            <Label>显示</Label>
            <div className="flex h-9 items-center gap-2">
              <StatusSwitch
                checked={form.visible}
                aria-label="字段显示状态"
                data-testid="field-display-switch"
                onCheckedChange={(checked) => set("visible", checked)}
              />
              <span className="text-sm text-muted-foreground">
                {form.visible ? "显示" : "隐藏（仅影响显示）"}
              </span>
            </div>
          </div>
        </div>

        <div className="space-y-1">
          <Label>启用状态</Label>
          {field?.is_system ? (
            <p className="text-sm text-muted-foreground">
              系统字段不能停用，只能隐藏。
            </p>
          ) : (
            <div className="flex items-center gap-2">
              <StatusSwitch
                checked={form.isActive}
                aria-label="字段启用状态"
                onCheckedChange={(checked) => set("isActive", checked)}
              />
              <span className="text-sm text-muted-foreground">
                {form.isActive ? "启用" : "停用"}
              </span>
            </div>
          )}
          {errors.is_active && (
            <p className="text-xs text-destructive">{errors.is_active}</p>
          )}
        </div>

        <div className="space-y-1">
          <Label htmlFor="edit-field-note">备注</Label>
          <Input
            id="edit-field-note"
            value={form.note}
            onChange={(event) => set("note", event.target.value)}
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor="edit-field-change-note">修订说明</Label>
          <Input
            id="edit-field-change-note"
            data-testid="field-edit-change-note"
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
