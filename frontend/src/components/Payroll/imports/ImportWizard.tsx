import { useQueryClient } from "@tanstack/react-query"
import { type ChangeEvent, useEffect, useState } from "react"

import type { PayrollImportPreviewPublic } from "@/client"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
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
import { getErrorDetail, getErrorMessage } from "@/lib/api-error"
import {
  MappingStep,
  mappingProblems,
  overridesFromSelections,
  selectionsFromPreview,
} from "./MappingStep"
import { PreviewStep } from "./PreviewStep"
import {
  type ImportColumnMapping,
  importBatchesQueryKey,
  invalidateInputQueries,
  useCommitImport,
  useDiscardImport,
  useImportableFieldDefs,
  useMappingTemplate,
  usePreviewImport,
} from "./queries"

const MAX_FILE_BYTES = 10 * 1024 * 1024
const ALLOWED_EXTENSIONS = [".csv", ".tsv", ".xlsx"]

const SAMPLE_TEXT = `工号\t姓名\t话费\t车补\t其他\t生产奖\t提成\t行政扣减\t本期社保\t本期个税\t已发
E001\t张三\t100\t300\t0\t300\t0\t0\t-735\t-180\t0
E002\t李四\t100\t200\t0\t0\t0\t0\t-892.5\t-255\t0`

type Step = 1 | 2 | 3
type InputMode = "upload" | "paste"

function fileProblem(file: File): string | null {
  const lowered = file.name.toLowerCase()
  if (!ALLOWED_EXTENSIONS.some((extension) => lowered.endsWith(extension))) {
    return "仅支持 .csv、.tsv、.xlsx 文件；旧版 .xls 和启用宏的文件请另存为 .xlsx。"
  }
  if (file.size > MAX_FILE_BYTES) {
    return "文件大小超过 10 MB 限制。"
  }
  return null
}

interface ImportWizardProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  companyId: string
  month: string
}

/** Upload/paste → mapping → preview → commit wizard (spec 13.2). */
export function ImportWizard({
  open,
  onOpenChange,
  companyId,
  month,
}: ImportWizardProps) {
  const { showErrorToast, showSuccessToast } = useCustomToast()
  const queryClient = useQueryClient()
  const previewMutation = usePreviewImport()
  const commitMutation = useCommitImport()
  const discardMutation = useDiscardImport()
  const fieldsQuery = useImportableFieldDefs()
  const templateQuery = useMappingTemplate(companyId)
  const [step, setStep] = useState<Step>(1)
  const [mode, setMode] = useState<InputMode>("upload")
  const [file, setFile] = useState<File | null>(null)
  const [text, setText] = useState("")
  const [sheetName, setSheetName] = useState("")
  const [sheetOptions, setSheetOptions] = useState<string[]>([])
  const [preview, setPreview] = useState<PayrollImportPreviewPublic | null>(
    null,
  )
  const [selections, setSelections] = useState<Record<number, string>>({})
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  const fields = fieldsQuery.data ?? []
  const template = templateQuery.data?.column_mapping ?? null

  useEffect(() => {
    if (!open) return
    setStep(1)
    setMode("upload")
    setFile(null)
    setText("")
    setSheetName("")
    setSheetOptions([])
    setPreview(null)
    setSelections({})
    setErrorMessage(null)
  }, [open])

  const discardSilently = async (batchId: string) => {
    try {
      await discardMutation.mutateAsync(batchId)
    } catch {
      // The preview will expire on its own; closing must never be blocked.
    }
  }

  const closeWizard = (nextOpen: boolean) => {
    if (!nextOpen && preview && preview.batch.status === "preview") {
      void discardSilently(preview.batch.id)
    }
    onOpenChange(nextOpen)
  }

  const runPreview = async (options: {
    sheetName?: string | null
    columnMapping?: ImportColumnMapping | null
  }) => {
    const useFile = mode === "upload"
    if (useFile && !file) {
      showErrorToast("请先选择要导入的文件。")
      return null
    }
    if (!useFile && !text.trim()) {
      showErrorToast("请先粘贴要导入的内容。")
      return null
    }
    const previousId = preview?.batch.id ?? null
    try {
      const result = await previewMutation.mutateAsync({
        companyId,
        month,
        file: useFile ? file : null,
        text: useFile ? null : text,
        sheetName: options.sheetName ?? (sheetName || null),
        columnMapping: options.columnMapping ?? null,
      })
      setPreview(result)
      setSelections(selectionsFromPreview(result, template))
      setSheetOptions([])
      setErrorMessage(null)
      if (previousId !== null && previousId !== result.batch.id) {
        void discardSilently(previousId)
      }
      return result
    } catch (error) {
      const detail = getErrorDetail(error)
      if (detail?.code === "sheet_required") {
        const names = (detail.field_errors?.sheet_name ?? "")
          .split(",")
          .map((name) => name.trim())
          .filter(Boolean)
        setSheetOptions(names)
        if (names.length > 0) setSheetName(names[0])
        setErrorMessage(detail.message)
        return null
      }
      const message = detail?.message ?? getErrorMessage(error)
      setErrorMessage(message)
      showErrorToast(message)
      return null
    }
  }

  const nextFromInput = async () => {
    const result = await runPreview({})
    if (result) setStep(2)
  }

  const problems = preview
    ? mappingProblems(
        preview.batch.header_columns.map((column) => `${column}`),
        selections,
        fields,
      )
    : []

  const applyMapping = async () => {
    if (!preview || problems.length > 0) return
    const result = await runPreview({
      columnMapping: overridesFromSelections(
        selections,
        preview.batch.column_mapping ?? {},
        preview.batch.header_columns.map((column) => `${column}`),
      ),
    })
    if (result) setStep(3)
  }

  const commit = async () => {
    if (!preview?.can_commit) return
    try {
      const result = await commitMutation.mutateAsync(preview.batch.id)
      showSuccessToast(
        `导入已提交，输入版本升至 v${result.input_version}；请重新核算。`,
      )
      onOpenChange(false)
      void queryClient.invalidateQueries({
        queryKey: importBatchesQueryKey(companyId, month, { status: "all" }),
      })
      void invalidateInputQueries(queryClient)
    } catch (error) {
      const detail = getErrorDetail(error)
      const message = detail?.message ?? getErrorMessage(error)
      setErrorMessage(message)
      showErrorToast(message)
    }
  }

  const discard = async () => {
    if (!preview) return
    try {
      await discardMutation.mutateAsync(preview.batch.id)
      showSuccessToast("预览批次已丢弃。")
      onOpenChange(false)
    } catch (error) {
      showErrorToast(getErrorMessage(error))
    }
  }

  const selectFile = (event: ChangeEvent<HTMLInputElement>) => {
    const next = event.target.files?.[0] ?? null
    if (!next) {
      setFile(null)
      return
    }
    const problem = fileProblem(next)
    if (problem) {
      showErrorToast(problem)
      event.target.value = ""
      setFile(null)
      return
    }
    setFile(next)
    setErrorMessage(null)
  }

  const busy =
    previewMutation.isPending ||
    commitMutation.isPending ||
    discardMutation.isPending
  const steps = [
    { n: 1, label: "上传 / 粘贴" },
    { n: 2, label: "列映射" },
    { n: 3, label: "预览校验" },
  ]

  return (
    <Dialog open={open} onOpenChange={closeWizard}>
      <DialogContent
        className="max-h-[92vh] overflow-y-auto sm:max-w-5xl"
        data-testid="import-wizard"
      >
        <DialogHeader>
          <DialogTitle>月度导入 · {month}</DialogTitle>
          <DialogDescription>
            上传或粘贴薪资自有列，核对映射与预览后提交。提交只更新输入，不自动核算。
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-wrap gap-2 text-sm">
          {steps.map((item) => (
            <div
              key={item.n}
              className={`flex items-center gap-1.5 rounded-full border px-3 py-1 ${
                step === item.n
                  ? "border-primary bg-primary/5 font-medium"
                  : step > item.n
                    ? "text-foreground"
                    : "text-muted-foreground"
              }`}
            >
              <span className="flex size-5 items-center justify-center rounded-full border text-xs">
                {item.n}
              </span>
              {item.label}
            </div>
          ))}
        </div>

        {step === 1 && (
          <div className="space-y-4" data-testid="import-input-step">
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant={mode === "upload" ? "default" : "outline"}
                size="sm"
                onClick={() => setMode("upload")}
              >
                上传文件
              </Button>
              <Button
                type="button"
                variant={mode === "paste" ? "default" : "outline"}
                size="sm"
                onClick={() => setMode("paste")}
              >
                粘贴内容
              </Button>
            </div>
            {mode === "upload" ? (
              <div className="space-y-1.5">
                <Label htmlFor="payroll-import-file">选择导入文件</Label>
                <Input
                  id="payroll-import-file"
                  aria-label="选择导入文件"
                  type="file"
                  accept=".csv,.tsv,.xlsx"
                  onChange={selectFile}
                />
                <p className="text-xs text-muted-foreground">
                  支持 .csv、.tsv、.xlsx；单文件不超过 10 MB，最多 100,000 行。
                </p>
                {file && (
                  <p className="text-sm" data-testid="selected-file">
                    已选择：{file.name}（{(file.size / 1024).toFixed(1)} KB）
                  </p>
                )}
              </div>
            ) : (
              <div className="space-y-1.5">
                <Label htmlFor="payroll-import-text">粘贴导入内容</Label>
                <Textarea
                  id="payroll-import-text"
                  aria-label="粘贴导入内容"
                  className="min-h-40 font-mono text-sm"
                  placeholder={SAMPLE_TEXT}
                  value={text}
                  onChange={(event) => setText(event.target.value)}
                />
                <p className="text-xs text-muted-foreground">
                  支持 Tab、逗号或竖线分隔；第一段非空行必须是表头。
                </p>
              </div>
            )}
            {sheetOptions.length > 0 && (
              <div className="space-y-1.5">
                <Label>选择工作表</Label>
                <Select value={sheetName} onValueChange={setSheetName}>
                  <SelectTrigger className="w-[260px]" aria-label="选择工作表">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {sheetOptions.map((name) => (
                      <SelectItem key={name} value={name}>
                        {name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            )}
            {errorMessage && (
              <div
                className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive"
                data-testid="import-error"
              >
                {errorMessage}
              </div>
            )}
          </div>
        )}

        {step === 2 && preview && (
          <MappingStep
            preview={preview}
            fields={fields}
            selections={selections}
            onChange={setSelections}
            problems={problems}
          />
        )}

        {step === 3 && preview && (
          <div className="space-y-4">
            <PreviewStep preview={preview} fields={fields} />
            {errorMessage && (
              <div
                className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive"
                data-testid="import-error"
              >
                {errorMessage}
              </div>
            )}
          </div>
        )}

        <div className="flex flex-wrap items-center justify-end gap-2 border-t pt-3">
          {step === 1 && (
            <>
              <Button
                type="button"
                variant="ghost"
                onClick={() => closeWizard(false)}
                disabled={busy}
              >
                取消
              </Button>
              <LoadingButton
                type="button"
                loading={previewMutation.isPending}
                onClick={() => {
                  void nextFromInput()
                }}
                data-testid="import-next"
              >
                下一步 · 列映射
              </LoadingButton>
            </>
          )}
          {step === 2 && (
            <>
              <Button
                type="button"
                variant="ghost"
                onClick={() => setStep(1)}
                disabled={busy}
              >
                上一步
              </Button>
              <LoadingButton
                type="button"
                loading={previewMutation.isPending}
                disabled={problems.length > 0}
                onClick={() => {
                  void applyMapping()
                }}
                data-testid="import-apply-mapping"
              >
                下一步 · 预览校验
              </LoadingButton>
            </>
          )}
          {step === 3 && (
            <>
              <Button
                type="button"
                variant="ghost"
                onClick={() => setStep(2)}
                disabled={busy}
              >
                上一步
              </Button>
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  void discard()
                }}
                disabled={busy}
                data-testid="import-discard"
              >
                丢弃预览
              </Button>
              <LoadingButton
                type="button"
                loading={commitMutation.isPending}
                disabled={!preview?.can_commit}
                onClick={() => {
                  void commit()
                }}
                data-testid="import-commit"
              >
                提交导入
              </LoadingButton>
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
