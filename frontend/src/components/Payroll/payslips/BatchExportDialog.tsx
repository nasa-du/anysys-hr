import { useEffect, useState } from "react"
import { toast } from "sonner"

import type { ExportJobCreate } from "@/client"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { getRequestErrorMessage } from "@/lib/api-error"
import {
  PAYROLL_EXPORT_MODE_LABELS,
  type PayrollExportMode,
} from "@/lib/payroll-enums"
import { useCreateExportJob } from "./exports-queries"

type BatchFormat = ExportJobCreate["export_type"]
type Scope = "filter" | "selected"

interface BatchExportDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  companyId: string
  month: string
  mode: PayrollExportMode
  availability: { official: boolean; preview: boolean }
  keyword: string
  employeeCount: number
  selectedIds: string[]
  onCreated: () => void
}

/**
 * Batch payslip creation: choose ZIP or merged PDF, the official/preview
 * source, and either the current filter or the checked subset. The server
 * rejects zero matches and more than 1000 employees and deduplicates an
 * identical queued/running job.
 */
export function BatchExportDialog({
  open,
  onOpenChange,
  companyId,
  month,
  mode,
  availability,
  keyword,
  employeeCount,
  selectedIds,
  onCreated,
}: BatchExportDialogProps) {
  const createJob = useCreateExportJob(companyId, month)
  const [format, setFormat] = useState<BatchFormat>("payslip_zip")
  const [selectedMode, setSelectedMode] = useState<PayrollExportMode>(mode)
  const [scope, setScope] = useState<Scope>(
    selectedIds.length > 0 ? "selected" : "filter",
  )

  useEffect(() => {
    if (!open) return
    setFormat("payslip_zip")
    setSelectedMode(mode)
    setScope(selectedIds.length > 0 ? "selected" : "filter")
  }, [open, mode, selectedIds.length])

  const modeOptions = (["official", "preview"] as const).filter(
    (option) => availability[option],
  )
  const canSubmit =
    !createJob.isPending &&
    (scope === "filter" || selectedIds.length > 0) &&
    modeOptions.includes(selectedMode)

  const submit = () => {
    if (!canSubmit) return
    const body =
      scope === "selected"
        ? { employee_ids: selectedIds }
        : keyword.trim()
          ? { filter: { keyword: keyword.trim() } }
          : {}
    createJob.mutate(
      {
        export_type: format,
        mode: selectedMode,
        ...body,
      },
      {
        onSuccess: (job) => {
          toast.success(
            job.status === "queued"
              ? "导出任务已创建，可在「导出作业」查看进度"
              : "已有相同的导出任务，已为你打开",
          )
          onCreated()
          onOpenChange(false)
        },
        onError: (error) => {
          toast.error(getRequestErrorMessage(error))
        },
      },
    )
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="batch-export-dialog">
        <DialogHeader>
          <DialogTitle>批量导出工资条</DialogTitle>
          <DialogDescription>
            压缩包内每位员工一个 PDF；合并 PDF
            为一份文件、每位员工一页。单次最多 1000 人，文件在生成完成 24
            小时后过期。
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="batch-export-format">格式</Label>
            <Select
              value={format}
              onValueChange={(value) => setFormat(value as BatchFormat)}
            >
              <SelectTrigger
                id="batch-export-format"
                data-testid="batch-export-format"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="payslip_zip">
                  ZIP 压缩包（每人一个 PDF）
                </SelectItem>
                <SelectItem value="payslip_merged">
                  合并 PDF（一份文件，每人一页）
                </SelectItem>
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-2">
            <Label htmlFor="batch-export-mode">口径</Label>
            <Select
              value={selectedMode}
              onValueChange={(value) =>
                setSelectedMode(value as PayrollExportMode)
              }
            >
              <SelectTrigger
                id="batch-export-mode"
                data-testid="batch-export-mode"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {modeOptions.map((option) => (
                  <SelectItem key={option} value={option}>
                    {PAYROLL_EXPORT_MODE_LABELS[option]}工资条
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-2">
            <Label htmlFor="batch-export-scope">范围</Label>
            <Select
              value={scope}
              onValueChange={(value) => setScope(value as Scope)}
            >
              <SelectTrigger
                id="batch-export-scope"
                data-testid="batch-export-scope"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="filter">
                  当前筛选的全部员工（{employeeCount} 人）
                </SelectItem>
                <SelectItem
                  value="selected"
                  disabled={selectedIds.length === 0}
                >
                  已勾选的员工（{selectedIds.length} 人）
                </SelectItem>
              </SelectContent>
            </Select>
          </div>

          <p className="text-xs text-muted-foreground">
            {keyword.trim()
              ? `按当前工号/姓名筛选「${keyword.trim()}」导出。`
              : "未填写筛选时导出当前口径下的全部员工。"}
            正式工资条读取已发快照，预览工资条读取当前成功核算批次；两者不会混入同一任务。
          </p>
        </div>

        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            onClick={() => onOpenChange(false)}
          >
            取消
          </Button>
          <Button
            type="button"
            data-testid="batch-export-submit"
            disabled={!canSubmit}
            onClick={submit}
          >
            {createJob.isPending ? "创建中…" : "创建导出任务"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
