import { useQuery } from "@tanstack/react-query"
import { RotateCcw } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"

import {
  type FormulaErrorPublic,
  type FormulaFieldPublic,
  type FormulaFunctionPublic,
  type FormulaParameterPublic,
  PayrollFormulasService,
} from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { currentShanghaiMonth } from "@/lib/month"
import { FormulaTrialResult } from "./FormulaTrialResult"
import {
  asciiFormula,
  FUNCTION_SNIPPETS,
  functionCursorOffset,
  insertToken,
} from "./formula-alias"

interface FormulaEditorProps {
  companyId: string
  fieldKey: string
  value: string
  onChange: (value: string) => void
  fields: FormulaFieldPublic[]
  parameters: FormulaParameterPublic[]
  functions: FormulaFunctionPublic[]
  calcSchemeId?: string | null
  trialRevision?: number
  onRestore?: () => void
  restoreLabel?: string
  disabled?: boolean
  showTrial?: boolean
  serverErrors?: FormulaErrorPublic[]
  testId?: string
}

/** Textarea, insertion palette, ASCII preview, and live trial for one formula. */
export function FormulaEditor({
  companyId,
  fieldKey,
  value,
  onChange,
  fields,
  parameters,
  functions,
  calcSchemeId = null,
  trialRevision = 0,
  onRestore,
  restoreLabel = "恢复默认",
  disabled = false,
  showTrial = true,
  serverErrors = [],
  testId = "formula-editor",
}: FormulaEditorProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)
  const [debounced, setDebounced] = useState(value)

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), 500)
    return () => window.clearTimeout(timer)
  }, [value])

  const aliases = useMemo(
    () =>
      fields.map((field) => ({
        field_key: field.field_key,
        label: field.label,
      })),
    [fields],
  )
  const ascii = useMemo(
    () => asciiFormula(debounced, aliases),
    [debounced, aliases],
  )
  const activeFields = useMemo(
    () => fields.filter((field) => field.is_active),
    [fields],
  )

  const trialQuery = useQuery({
    queryKey: [
      "payroll",
      "formula-trial",
      companyId,
      calcSchemeId ?? "none",
      trialRevision,
      fieldKey,
      ascii,
    ],
    queryFn: async () => {
      const response = await PayrollFormulasService.trialFormula({
        body: {
          company_id: companyId,
          month: currentShanghaiMonth(),
          calc_scheme_id: calcSchemeId,
          field_key: fieldKey,
          formula: ascii,
          sample: true,
        },
      })
      return response.data
    },
    enabled: showTrial && ascii.trim().length > 0,
    retry: false,
  })

  const validationQuery = useQuery({
    queryKey: [
      "payroll",
      "formula-validation",
      calcSchemeId ?? "none",
      trialRevision,
      fieldKey,
      ascii,
    ],
    queryFn: async () => {
      const response = await PayrollFormulasService.validateFormula({
        body: {
          field_key: fieldKey,
          formula: ascii,
          calc_scheme_id: calcSchemeId,
        },
      })
      return response.data
    },
    enabled: showTrial && ascii.trim().length > 0,
    retry: false,
  })
  const validation = validationQuery.data

  const insert = (token: string, cursorOffset: number | null) => {
    if (disabled) return
    const textarea = textareaRef.current
    const start = textarea?.selectionStart ?? value.length
    const end = textarea?.selectionEnd ?? value.length
    const result = insertToken(value, token, start, end)
    onChange(result.value)
    if (textarea) {
      window.requestAnimationFrame(() => {
        textarea.focus()
        const cursor =
          cursorOffset === null
            ? result.cursor
            : result.tokenStart + cursorOffset
        textarea.setSelectionRange(cursor, cursor)
      })
    }
  }

  const insertField = (field: FormulaFieldPublic) => insert(field.label, null)
  const insertFunction = (func: FormulaFunctionPublic) => {
    const snippet =
      FUNCTION_SNIPPETS[func.name.toUpperCase()] ?? `${func.name}()`
    insert(snippet, functionCursorOffset(func.name))
  }
  const insertParameter = (parameter: FormulaParameterPublic) =>
    insert(`{${parameter.key}}`, null)

  const handleRestore = () => {
    if (!onRestore) return
    onRestore()
    const textarea = textareaRef.current
    if (textarea) {
      window.requestAnimationFrame(() => textarea.focus())
    }
  }

  return (
    <div className="space-y-3" data-testid={testId}>
      <div className="grid gap-3 lg:grid-cols-[1fr_260px]">
        <div className="space-y-2">
          <Textarea
            ref={textareaRef}
            rows={6}
            className="font-mono text-sm"
            aria-label="公式编辑器"
            data-testid={`${testId}-input`}
            value={value}
            disabled={disabled}
            onChange={(event) => onChange(event.target.value)}
          />
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-muted-foreground">
              编辑器显示中文标签；保存时转换为 ASCII 字段键。
            </span>
            {onRestore && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={disabled}
                data-testid={`${testId}-restore`}
                onClick={handleRestore}
              >
                <RotateCcw className="mr-1 size-3.5" />
                {restoreLabel}
              </Button>
            )}
          </div>
          <details className="rounded-md border bg-muted/30 px-2 py-1">
            <summary className="cursor-pointer text-xs text-muted-foreground">
              保存用 ASCII 公式
            </summary>
            <code
              className="mt-1 block break-all text-xs"
              data-testid={`${testId}-ascii`}
            >
              {ascii || "—"}
            </code>
          </details>
          {validation?.valid && (
            <div
              className="rounded-md border bg-muted/30 px-2 py-1 text-xs text-muted-foreground"
              data-testid={`${testId}-dependencies`}
            >
              <p>
                直接依赖：
                {validation.dependencies?.length
                  ? validation.dependencies.join("、")
                  : "无"}
              </p>
              <p className="truncate">
                计算顺序：
                {validation.topological_order?.length
                  ? validation.topological_order.join(" → ")
                  : "—"}
              </p>
            </div>
          )}
          {serverErrors.length > 0 && (
            <div
              className="space-y-1 rounded-md border border-destructive/40 bg-destructive/5 p-2 text-sm text-destructive"
              data-testid={`${testId}-server-errors`}
            >
              {serverErrors.map((error, index) => (
                <p key={`${error.code}-${index}`}>
                  <code className="text-xs">{error.code}</code> ·{" "}
                  {error.message}
                </p>
              ))}
            </div>
          )}
        </div>

        <div className="space-y-3 rounded-md border p-2">
          <div>
            <p className="mb-1 text-xs font-medium text-muted-foreground">
              字段
            </p>
            <div className="flex max-h-36 flex-wrap gap-1 overflow-auto">
              {activeFields.map((field) => (
                <Button
                  key={field.field_key}
                  type="button"
                  variant="secondary"
                  size="sm"
                  className="h-6 px-2 text-xs"
                  title={field.field_key}
                  disabled={disabled}
                  data-testid={`${testId}-insert-${field.field_key}`}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => insertField(field)}
                >
                  {field.label}
                </Button>
              ))}
            </div>
          </div>
          <div>
            <p className="mb-1 text-xs font-medium text-muted-foreground">
              函数
            </p>
            <div className="flex flex-wrap gap-1">
              {functions.map((func) => (
                <Button
                  key={func.name}
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-6 px-2 font-mono text-xs"
                  title={func.description}
                  disabled={disabled}
                  data-testid={`${testId}-insert-fn-${func.name}`}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => insertFunction(func)}
                >
                  {func.name}
                </Button>
              ))}
            </div>
          </div>
          <div>
            <p className="mb-1 text-xs font-medium text-muted-foreground">
              参数
            </p>
            <div className="flex flex-wrap gap-1">
              {parameters.map((parameter) => (
                <Button
                  key={parameter.key}
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-6 px-2 text-xs"
                  title={`${parameter.label} · {${parameter.key}}`}
                  disabled={disabled}
                  data-testid={`${testId}-insert-param-${parameter.key}`}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => insertParameter(parameter)}
                >
                  {parameter.label}
                </Button>
              ))}
            </div>
          </div>
          <Badge variant="secondary" className="text-[10px]">
            点击插入当前光标位置
          </Badge>
        </div>
      </div>

      {showTrial && (
        <div className="rounded-md border bg-muted/20 p-3">
          <div className="mb-2 flex items-center justify-between gap-2">
            <p className="text-sm font-medium">实时试算</p>
            <Badge variant="outline" className="text-[10px]">
              不写入结果
            </Badge>
          </div>
          <FormulaTrialResult
            trial={trialQuery.data}
            isLoading={trialQuery.isFetching}
            errorMessage={
              trialQuery.isError ? "试算失败，请检查公式或稍后重试。" : null
            }
          />
        </div>
      )}
    </div>
  )
}
