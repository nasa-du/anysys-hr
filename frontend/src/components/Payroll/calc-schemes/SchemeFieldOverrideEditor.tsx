import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"

import {
  type CalcSchemeFormulasPublic,
  type FormulaCatalogPublic,
  type FormulaErrorPublic,
  PayrollCalcSchemesService,
} from "@/client"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { LoadingButton } from "@/components/ui/loading-button"
import useCustomToast from "@/hooks/useCustomToast"
import { getErrorDetail, getRequestErrorMessage } from "@/lib/api-error"
import { FormulaEditor } from "../formulas/FormulaEditor"
import { asciiFormula, displayFormula } from "../formulas/formula-alias"
import { invalidateSchemeQueries } from "./queries"

interface SchemeFieldOverrideEditorProps {
  companyId: string
  schemeId: string
  schemeLabel: string
  fieldKey: string
  catalog: FormulaCatalogPublic
  formulas: CalcSchemeFormulasPublic
  onSaved: () => void
  testIdPrefix?: string
}

/**
 * Edit one field's override inside one calculation scheme. The aggregate PUT
 * always sends the complete override set, so every other saved override is
 * preserved and an omitted field is deleted.
 */
export function SchemeFieldOverrideEditor({
  companyId,
  schemeId,
  schemeLabel,
  fieldKey,
  catalog,
  formulas,
  onSaved,
  testIdPrefix = "scheme-formula",
}: SchemeFieldOverrideEditorProps) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const fields = catalog.fields
  const catalogField = fields.find((field) => field.field_key === fieldKey)
  const effective = formulas.effective_formulas.find(
    (item) => item.field_key === fieldKey,
  )
  const override = formulas.overrides.find(
    (item) => item.field_key === fieldKey,
  )
  const defaultFormula = catalogField?.default_formula ?? ""
  const [formulaText, setFormulaText] = useState("")
  const [changeNote, setChangeNote] = useState("")
  const [serverErrors, setServerErrors] = useState<FormulaErrorPublic[]>([])

  useEffect(() => {
    if (!effective) return
    setFormulaText(displayFormula(override?.formula ?? defaultFormula, fields))
    setServerErrors([])
  }, [defaultFormula, effective, fields, override?.formula])

  const saveMutation = useMutation({
    mutationFn: async () => {
      const ascii = asciiFormula(formulaText, fields).trim()
      const next: Array<{ field_key: string; formula: string; note?: string }> =
        formulas.overrides
          .filter((item) => item.field_key !== fieldKey)
          .map((item) => ({
            field_key: item.field_key,
            formula: item.formula,
            note: item.note ?? undefined,
          }))
      if (ascii && ascii !== defaultFormula.trim()) {
        next.push({ field_key: fieldKey, formula: ascii })
      }
      const response =
        await PayrollCalcSchemesService.replaceCalcSchemeFormulas({
          path: { scheme_id: schemeId },
          body: {
            formulas: next,
            base_revision_no: formulas.revision_no,
            change_note: changeNote.trim() === "" ? null : changeNote.trim(),
          },
        })
      return response.data
    },
    onSuccess: (updated) => {
      const saved = updated.overrides.find(
        (item) => item.field_key === fieldKey,
      )
      showSuccessToast(
        saved
          ? `公式覆盖已保存（r${updated.revision_no}）`
          : "已恢复默认公式并保存",
      )
      setChangeNote("")
      setServerErrors([])
      onSaved()
    },
    onError: (error) => {
      const detail = getErrorDetail(error)
      if (detail?.code === "config_revision_conflict") {
        showErrorToast(detail.message)
        invalidateSchemeQueries(queryClient)
        return
      }
      if (detail?.code === "formula_invalid") {
        setServerErrors(detail.formula_errors ?? [])
        showErrorToast("公式校验未通过，保存已拒绝")
        return
      }
      showErrorToast(getRequestErrorMessage(error))
    },
    onSettled: () => {
      invalidateSchemeQueries(queryClient)
    },
  })

  if (!catalogField || !effective || catalogField.calc_mode !== "formula") {
    return null
  }

  const restoreDefault = () => {
    setFormulaText(displayFormula(defaultFormula, fields))
    setServerErrors([])
  }

  return (
    <div className="space-y-3" data-testid={`${testIdPrefix}-section`}>
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-sm font-medium">方案覆盖 · {effective.label}</p>
        <Badge
          variant={override ? "default" : "secondary"}
          data-testid={`${testIdPrefix}-source`}
        >
          {override ? "覆盖" : "默认"}
        </Badge>
        <span className="text-xs text-muted-foreground">
          方案 {schemeLabel} · 默认公式{" "}
          <code className="break-all">{defaultFormula}</code>
        </span>
      </div>
      <FormulaEditor
        companyId={companyId}
        fieldKey={fieldKey}
        value={formulaText}
        onChange={(value) => {
          setFormulaText(value)
          setServerErrors([])
        }}
        fields={fields}
        parameters={catalog.numeric_parameters}
        functions={catalog.functions}
        calcSchemeId={schemeId}
        trialRevision={formulas.revision_no}
        onRestore={restoreDefault}
        restoreLabel="恢复默认"
        serverErrors={serverErrors}
        testId={`${testIdPrefix}-editor`}
      />
      <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
        <div className="flex-1 space-y-1">
          <label
            className="text-sm font-medium"
            htmlFor={`${testIdPrefix}-change-note`}
          >
            修订说明
          </label>
          <Input
            id={`${testIdPrefix}-change-note`}
            placeholder="说明本次公式调整（可选）"
            value={changeNote}
            onChange={(event) => setChangeNote(event.target.value)}
          />
        </div>
        <LoadingButton
          size="sm"
          loading={saveMutation.isPending}
          data-testid={`${testIdPrefix}-save`}
          onClick={() => saveMutation.mutate()}
        >
          保存公式覆盖
        </LoadingButton>
      </div>
    </div>
  )
}
