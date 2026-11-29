import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"

import {
  type FieldDefPublic,
  type FormulaCatalogPublic,
  type FormulaErrorPublic,
  PayrollFieldDefsService,
} from "@/client"
import { FormDrawer } from "@/components/BasicManagement/shared/FormDrawer"
import { StatusSwitch } from "@/components/BasicManagement/shared/StatusSwitch"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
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
import {
  getErrorDetail,
  getFieldErrors,
  getRequestErrorMessage,
} from "@/lib/api-error"
import {
  CUSTOM_FIELD_CALC_MODE_OPTIONS,
  SALARY_FIELD_CATEGORY_OPTIONS,
  type SalaryFieldCalcMode,
  type SalaryFieldCategory,
} from "@/lib/payroll-enums"
import { FormulaEditor } from "../formulas/FormulaEditor"
import { asciiFormula } from "../formulas/formula-alias"
import { invalidateFieldQueries } from "./queries"

interface FieldDefCreateFormProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onCreated: (field: FieldDefPublic) => void
  companyId: string
  catalog: FormulaCatalogPublic | undefined
}

interface FormState {
  fieldKey: string
  label: string
  category: SalaryFieldCategory
  calcMode: SalaryFieldCalcMode
  formula: string
  fixedValue: string
  displayOrder: string
  visible: boolean
  note: string
}

const EMPTY: FormState = {
  fieldKey: "",
  label: "",
  category: "addon",
  calcMode: "formula",
  formula: "",
  fixedValue: "",
  displayOrder: "",
  visible: true,
  note: "",
}

const FIELD_KEY_PATTERN = /^[a-z][a-z0-9_]{0,63}$/

/** Create a custom formula, import, or fixed field. */
export function FieldDefCreateForm({
  open,
  onOpenChange,
  onCreated,
  companyId,
  catalog,
}: FieldDefCreateFormProps) {
  const [form, setForm] = useState<FormState>(EMPTY)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [formulaErrors, setFormulaErrors] = useState<FormulaErrorPublic[]>([])
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  useEffect(() => {
    if (open) {
      setForm(EMPTY)
      setErrors({})
      setFormulaErrors([])
    }
  }, [open])

  const fields = catalog?.fields ?? []
  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((current) => ({ ...current, [key]: value }))

  const mutation = useMutation({
    mutationFn: async () => {
      const nextErrors: Record<string, string> = {}
      if (!FIELD_KEY_PATTERN.test(form.fieldKey.trim())) {
        nextErrors.field_key = "小写字母开头，仅含小写字母、数字与下划线"
      }
      if (!form.label.trim()) nextErrors.label = "请输入字段名"
      if (form.calcMode === "formula" && !form.formula.trim()) {
        nextErrors.default_formula = "自定义公式字段必须提供非空默认公式"
      }
      if (form.calcMode === "fixed" && !form.fixedValue.trim()) {
        nextErrors.fixed_value = "请输入固定金额"
      }
      if (
        form.displayOrder.trim() !== "" &&
        !/^\d+$/.test(form.displayOrder.trim())
      ) {
        nextErrors.display_order = "请输入非负整数"
      }
      if (Object.keys(nextErrors).length > 0) {
        setErrors(nextErrors)
        return null
      }

      const response = await PayrollFieldDefsService.createFieldDef({
        body: {
          field_key: form.fieldKey.trim(),
          label: form.label.trim(),
          category: form.category,
          calc_mode: form.calcMode,
          default_formula:
            form.calcMode === "formula"
              ? asciiFormula(form.formula, fields)
              : null,
          fixed_value:
            form.calcMode === "fixed" ? form.fixedValue.trim() : null,
          display_order:
            form.displayOrder.trim() === "" ? null : Number(form.displayOrder),
          visible: form.visible,
          note: form.note.trim() === "" ? null : form.note.trim(),
        },
      })
      return response.data
    },
    onSuccess: (field) => {
      if (!field) return
      showSuccessToast(
        field.calc_mode === "formula"
          ? "自定义字段已创建，已加入全局字段目录"
          : "自定义字段已创建",
      )
      onOpenChange(false)
      onCreated(field)
    },
    onError: (error) => {
      const detail = getErrorDetail(error)
      setFormulaErrors(detail?.formula_errors ?? [])
      setErrors(getFieldErrors(error))
      if (!detail?.formula_errors?.length) {
        showErrorToast(getRequestErrorMessage(error))
      }
    },
    onSettled: () => {
      invalidateFieldQueries(queryClient)
    },
  })

  const editingFormula = form.calcMode === "formula"

  return (
    <FormDrawer
      open={open}
      onOpenChange={onOpenChange}
      title="新增字段"
      description="自定义字段全公司共享；字段键、类别与计算方式保存后不可修改。"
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
            <Label htmlFor="new-field-key">
              字段键 <span className="text-destructive">*</span>
            </Label>
            <Input
              id="new-field-key"
              placeholder="如 meal_allowance"
              autoComplete="off"
              value={form.fieldKey}
              onChange={(event) =>
                set("fieldKey", event.target.value.toLowerCase())
              }
            />
            <p className="text-xs text-muted-foreground">
              小写字母开头，保存后不可修改
            </p>
            {errors.field_key && (
              <p className="text-xs text-destructive">{errors.field_key}</p>
            )}
          </div>
          <div className="space-y-1">
            <Label htmlFor="new-field-label">
              字段名 <span className="text-destructive">*</span>
            </Label>
            <Input
              id="new-field-label"
              placeholder="如 餐补"
              value={form.label}
              onChange={(event) => set("label", event.target.value)}
            />
            {errors.label && (
              <p className="text-xs text-destructive">{errors.label}</p>
            )}
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label>类别</Label>
            <Select
              value={form.category}
              onValueChange={(value) =>
                set("category", value as SalaryFieldCategory)
              }
            >
              <SelectTrigger aria-label="类别">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {SALARY_FIELD_CATEGORY_OPTIONS.map((option) => (
                  <SelectItem key={option.value} value={option.value}>
                    {option.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <Label>计算方式</Label>
            <Select
              value={form.calcMode}
              onValueChange={(value) =>
                set("calcMode", value as SalaryFieldCalcMode)
              }
            >
              <SelectTrigger aria-label="计算方式">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {CUSTOM_FIELD_CALC_MODE_OPTIONS.map((option) => (
                  <SelectItem key={option.value} value={option.value}>
                    {option.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>

        {editingFormula ? (
          <div className="space-y-2">
            <Label>
              默认公式 <span className="text-destructive">*</span>
            </Label>
            {catalog ? (
              <FormulaEditor
                companyId={companyId}
                fieldKey={form.fieldKey || "custom_field"}
                value={form.formula}
                onChange={(value) => set("formula", value)}
                fields={fields}
                parameters={catalog.numeric_parameters}
                functions={catalog.functions}
                showTrial={false}
                testId="new-field-formula"
              />
            ) : (
              <Textarea
                rows={4}
                value={form.formula}
                onChange={(event) => set("formula", event.target.value)}
              />
            )}
            <p className="text-xs text-muted-foreground">
              必填；保存前会校验语法、引用、循环与安全限制，并检查所有启用方案。
            </p>
            {errors.default_formula && (
              <p className="text-xs text-destructive">
                {errors.default_formula}
              </p>
            )}
          </div>
        ) : form.calcMode === "fixed" ? (
          <div className="space-y-1">
            <Label htmlFor="new-field-fixed">
              固定金额 <span className="text-destructive">*</span>
            </Label>
            <Input
              id="new-field-fixed"
              inputMode="decimal"
              placeholder="如 200.00"
              value={form.fixedValue}
              onChange={(event) => set("fixedValue", event.target.value)}
            />
            {errors.fixed_value && (
              <p className="text-xs text-destructive">{errors.fixed_value}</p>
            )}
          </div>
        ) : (
          <p className="rounded-md border bg-muted/30 px-3 py-2 text-sm text-muted-foreground">
            导入字段会以字段名作为导入文件列名，并以字段键作为输入来源。
          </p>
        )}

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor="new-field-order">显示顺序</Label>
            <Input
              id="new-field-order"
              inputMode="numeric"
              placeholder="留空自动追加"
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
                onCheckedChange={(checked) => set("visible", checked)}
              />
              <span className="text-sm text-muted-foreground">
                {form.visible ? "在列表与工资条显示" : "仅隐藏显示，仍参与计算"}
              </span>
            </div>
          </div>
        </div>

        <div className="space-y-1">
          <Label htmlFor="new-field-note">备注</Label>
          <Input
            id="new-field-note"
            placeholder="用途与口径（可选）"
            value={form.note}
            onChange={(event) => set("note", event.target.value)}
          />
        </div>

        {formulaErrors.length > 0 && (
          <div
            className="space-y-1 rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive"
            data-testid="new-field-formula-errors"
          >
            {formulaErrors.map((error, index) => (
              <p key={`${error.code}-${index}`}>
                <code className="text-xs">{error.code}</code> · {error.message}
              </p>
            ))}
          </div>
        )}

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
            data-testid="field-create-submit"
          >
            创建字段
          </LoadingButton>
        </div>
      </form>
    </FormDrawer>
  )
}
