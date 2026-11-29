import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Database, History, Pencil } from "lucide-react"
import { useEffect, useState } from "react"

import {
  type ConfigRevisionPublic,
  type FieldDefPublic,
  type FormulaCatalogPublic,
  type FormulaErrorPublic,
  PayrollFieldDefsService,
} from "@/client"
import { Badge as BadgeTag } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { LoadingButton } from "@/components/ui/loading-button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import useCustomToast from "@/hooks/useCustomToast"
import { getErrorDetail, getRequestErrorMessage } from "@/lib/api-error"
import { formatDateTimeShanghai } from "@/lib/datetime"
import {
  SALARY_FIELD_CALC_MODE_LABELS,
  SALARY_FIELD_CATEGORY_LABELS,
  SALARY_FIELD_FORMAT_LABELS,
  SALARY_FIELD_FORMAT_SCALE_HINTS,
} from "@/lib/payroll-enums"
import { useActiveSchemes } from "../calc-schemes/active-schemes"
import { ConsistencyChecks } from "../formulas/ConsistencyChecks"
import { FormulaEditor } from "../formulas/FormulaEditor"
import { asciiFormula, displayFormula } from "../formulas/formula-alias"
import { RevisionHistory } from "../shared/RevisionHistory"
import { FieldSchemeOverrideSection } from "./FieldSchemeOverrideSection"
import { invalidateFieldQueries } from "./queries"

function formatLabel(format: FieldDefPublic["format"]): string {
  return `${SALARY_FIELD_FORMAT_LABELS[format]}（${SALARY_FIELD_FORMAT_SCALE_HINTS[format]}）`
}

interface FieldDefDetailProps {
  field: FieldDefPublic
  revisions: ConfigRevisionPublic[]
  companyId: string
  catalog: FormulaCatalogPublic | undefined
  onEdit: () => void
}

interface FormulaSectionProps {
  field: FieldDefPublic
  companyId: string
  catalog: FormulaCatalogPublic
}

function FieldFormulaSection({
  field,
  companyId,
  catalog,
}: FormulaSectionProps) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const fields = catalog.fields
  const savedDisplay = displayFormula(field.default_formula ?? "", fields)
  const [formula, setFormula] = useState(savedDisplay)
  const [errors, setErrors] = useState<string[]>([])
  const [serverErrors, setServerErrors] = useState<FormulaErrorPublic[]>([])
  const [warnings, setWarnings] = useState<string[]>([])
  const [changeNote, setChangeNote] = useState("")
  const schemeOptionsQuery = useActiveSchemes(companyId)
  const schemeOptions = schemeOptionsQuery.data ?? []
  const [trialSchemeId, setTrialSchemeId] = useState("none")
  const shippedDefault = field.system_default_formula ?? undefined

  useEffect(() => {
    if (schemeOptions.length === 0) {
      setTrialSchemeId("none")
      return
    }
    if (!schemeOptions.some((scheme) => scheme.id === trialSchemeId)) {
      setTrialSchemeId(schemeOptions[0].id)
    }
  }, [schemeOptions, trialSchemeId])

  const mutation = useMutation({
    mutationFn: async () => {
      const ascii = asciiFormula(formula, fields)
      if (!field.is_system && !ascii.trim()) {
        setErrors(["自定义公式字段必须提供非空默认公式"])
        return null
      }
      const response = await PayrollFieldDefsService.updateFieldDef({
        path: { field_def_id: field.id },
        body: {
          default_formula: ascii.trim() === "" ? null : ascii,
          base_revision_no: field.revision_no,
          change_note: changeNote.trim() === "" ? null : changeNote.trim(),
        },
      })
      return response.data
    },
    onSuccess: (updated) => {
      if (!updated) return
      showSuccessToast(
        `默认公式已保存（r${updated.revision_no}），所有未覆盖方案将使用新默认`,
      )
      setErrors([])
      setServerErrors([])
      setWarnings((updated.warnings ?? []).map((warning) => warning.message))
      setChangeNote("")
    },
    onError: (error) => {
      const detail = getErrorDetail(error)
      if (detail?.code === "config_revision_conflict") {
        showErrorToast(detail.message)
        invalidateFieldQueries(queryClient)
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
      invalidateFieldQueries(queryClient)
    },
  })

  const restoreDefault = () => {
    const source = shippedDefault ?? field.default_formula ?? ""
    setFormula(displayFormula(source, fields))
    setErrors([])
    setServerErrors([])
    setWarnings([])
  }

  return (
    <Card data-testid="field-formula-section">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          默认公式
          <BadgeTag variant="outline" className="text-[10px]">
            存储为 ASCII 字段键
          </BadgeTag>
        </CardTitle>
        <CardDescription>
          编辑后保存会追加修订；使用该字段且未覆盖的方案将采用新默认。
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-col gap-2 rounded-md border bg-muted/20 p-2 sm:flex-row sm:items-end">
          <div className="w-full max-w-sm space-y-1">
            <label className="text-sm font-medium" htmlFor="field-trial-scheme">
              试算方案
            </label>
            <Select value={trialSchemeId} onValueChange={setTrialSchemeId}>
              <SelectTrigger id="field-trial-scheme" aria-label="字段试算方案">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="none">不使用方案</SelectItem>
                {schemeOptions.map((scheme) => (
                  <SelectItem key={scheme.id} value={scheme.id}>
                    {scheme.calc_code} {scheme.calc_name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <p className="text-xs text-muted-foreground">
            试算默认公式时选择方案以纳入其覆盖；无方案时使用纯默认公式。
          </p>
        </div>
        <FormulaEditor
          companyId={companyId}
          fieldKey={field.field_key}
          trialRevision={field.revision_no}
          calcSchemeId={trialSchemeId === "none" ? null : trialSchemeId}
          value={formula}
          onChange={(value) => {
            setFormula(value)
            setErrors([])
            setServerErrors([])
            setWarnings([])
          }}
          fields={fields}
          parameters={catalog.numeric_parameters}
          functions={catalog.functions}
          onRestore={restoreDefault}
          restoreLabel={shippedDefault ? "恢复默认" : "撤销修改"}
          serverErrors={serverErrors}
          testId="field-formula"
        />
        {field.default_formula && (
          <div className="rounded-md border bg-muted/30 p-2">
            <p className="text-xs text-muted-foreground">当前已保存公式</p>
            <code
              className="break-all text-xs"
              data-testid="field-saved-formula"
            >
              {field.default_formula}
            </code>
          </div>
        )}
        {errors.map((error) => (
          <p key={error} className="text-sm text-destructive">
            {error}
          </p>
        ))}
        {warnings.length > 0 && (
          <div
            className="space-y-1 rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900"
            data-testid="field-formula-warnings"
          >
            {warnings.map((warning) => (
              <p key={warning}>{warning}</p>
            ))}
          </div>
        )}
        <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
          <div className="flex-1 space-y-1">
            <label
              className="text-sm font-medium"
              htmlFor="field-formula-change-note"
            >
              修订说明
            </label>
            <Input
              id="field-formula-change-note"
              placeholder="说明本次公式调整（可选）"
              value={changeNote}
              onChange={(event) => setChangeNote(event.target.value)}
            />
          </div>
          <LoadingButton
            size="sm"
            loading={mutation.isPending}
            data-testid="field-formula-save"
            onClick={() => mutation.mutate()}
          >
            保存默认公式
          </LoadingButton>
        </div>
        <ConsistencyChecks compact />
      </CardContent>
    </Card>
  )
}

function calcModeLabel(value: unknown): string {
  if (typeof value !== "string") return ""
  return (
    SALARY_FIELD_CALC_MODE_LABELS[
      value as keyof typeof SALARY_FIELD_CALC_MODE_LABELS
    ] ?? value
  )
}

function revisionSummary(revision: ConfigRevisionPublic) {
  const snapshot = revision.snapshot as Record<string, unknown>
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
      <span>{String(snapshot.label ?? "")}</span>
      <span>· {calcModeLabel(snapshot.calc_mode)}</span>
      <span>· 顺序 {String(snapshot.display_order ?? "")}</span>
      <span>
        · {snapshot.visible === false ? "隐藏" : "显示"} /{" "}
        {snapshot.is_active === false ? "停用" : "启用"}
      </span>
      {typeof snapshot.default_formula === "string" &&
        snapshot.default_formula && (
          <code className="max-w-72 truncate">{snapshot.default_formula}</code>
        )}
    </div>
  )
}

/** One field definition with its default formula editor and revisions. */
export function FieldDefDetail({
  field,
  revisions,
  companyId,
  catalog,
  onEdit,
}: FieldDefDetailProps) {
  return (
    <div className="space-y-4" data-testid="field-def-detail">
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2">
            <Database className="size-4" />
            {field.label}
            <BadgeTag variant={field.is_active ? "default" : "secondary"}>
              {field.is_active ? "启用" : "停用"}
            </BadgeTag>
            <BadgeTag variant={field.visible ? "outline" : "secondary"}>
              {field.visible ? "显示" : "隐藏"}
            </BadgeTag>
            <BadgeTag variant="outline">
              {field.is_system ? "系统字段" : "自定义字段"}
            </BadgeTag>
          </CardTitle>
          <CardDescription>
            <code>{field.field_key}</code> ·{" "}
            {SALARY_FIELD_CATEGORY_LABELS[field.category]} ·{" "}
            {SALARY_FIELD_CALC_MODE_LABELS[field.calc_mode]} · 修订 r
            {field.revision_no}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <dl className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt className="text-xs text-muted-foreground">显示顺序</dt>
              <dd className="font-medium tabular-nums">
                {field.display_order}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">格式</dt>
              <dd className="font-medium">{formatLabel(field.format)}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">来源键</dt>
              <dd>
                <code className="text-xs">{field.source_key ?? "—"}</code>
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">固定金额</dt>
              <dd className="font-medium tabular-nums">
                {field.fixed_value ?? "—"}
              </dd>
            </div>
          </dl>
          <p className="text-sm text-muted-foreground">
            {field.note ?? "暂无说明"}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={onEdit} data-testid="field-edit-button">
              <Pencil className="mr-2 size-4" />
              编辑字段
            </Button>
            <span className="text-xs text-muted-foreground">
              最近更新 {formatDateTimeShanghai(field.updated_at)}
            </span>
          </div>
          {!field.visible && (
            <p className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900">
              隐藏仅影响列表、工资条与报表显示；公式引用与导入仍然有效。
            </p>
          )}
          {field.is_system && (
            <p className="text-xs text-muted-foreground">
              系统字段不能停用，只能隐藏。
            </p>
          )}
        </CardContent>
      </Card>

      {field.calc_mode === "formula" && catalog && (
        <>
          <FieldFormulaSection
            key={`${field.id}-${field.revision_no}`}
            field={field}
            companyId={companyId}
            catalog={catalog}
          />
          <FieldSchemeOverrideSection
            field={field}
            companyId={companyId}
            catalog={catalog}
          />
        </>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <History className="size-4" />
            修订记录
          </CardTitle>
          <CardDescription>
            每次保存追加完整字段快照；相邻修订即前后对比。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <RevisionHistory
            revisions={revisions}
            entityLabel="字段"
            testId="field-revisions"
            revisionTestId={(versionNo) => `field-revision-${versionNo}`}
            summary={revisionSummary}
          />
        </CardContent>
      </Card>
    </div>
  )
}
