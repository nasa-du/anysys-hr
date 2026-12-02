import { useState } from "react"
import { toast } from "sonner"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { PAYROLL_BLANK_TEMPLATE } from "@/content/help/downloads"
import { useCompany } from "@/contexts/CompanyContext"
import { usePayrollMonth } from "@/contexts/PayrollMonthContext"
import { formatDateTimeShanghai } from "@/lib/datetime"
import { downloadImportTemplate } from "@/lib/import-template-download"
import { PAYROLL_IMPORT_BATCH_STATUS_LABELS } from "@/lib/payroll-enums"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import { AttendanceSourceCard } from "./AttendanceSourceCard"
import { BatchHistory } from "./BatchHistory"
import { ImportWizard } from "./ImportWizard"
import { ManualInputDrawer } from "./ManualInputDrawer"
import { useImportBatches } from "./queries"

/** 月度导入 workspace: attendance source, input summary, wizard, history. */
export function ImportsWorkspace() {
  const { month } = usePayrollMonth()
  const { selectedCompanyId } = useCompany()
  const query = useImportBatches(selectedCompanyId ?? "", month, "all")
  const [wizardOpen, setWizardOpen] = useState(false)
  const [manualOpen, setManualOpen] = useState(false)
  const [downloadingTemplate, setDownloadingTemplate] = useState(false)

  if (!selectedCompanyId) return null

  if (query.isLoading) return <LoadingState rows={4} />
  if (query.isError) {
    return (
      <ErrorState
        onRetry={() => {
          void query.refetch()
        }}
      />
    )
  }

  const context = query.data?.month
  const batches = query.data?.data ?? []
  const commits = batches.filter((batch) => batch.status === "committed")
  const active = commits[0] ?? null
  const editable =
    context === undefined ||
    context === null ||
    context.status === "draft" ||
    context.status === "calculated"

  const downloadTemplate = async () => {
    if (downloadingTemplate) return
    setDownloadingTemplate(true)
    try {
      await downloadImportTemplate(PAYROLL_BLANK_TEMPLATE, selectedCompanyId)
    } catch (error) {
      toast.error("下载失败", {
        description: error instanceof Error ? error.message : "请稍后重试。",
      })
    } finally {
      setDownloadingTemplate(false)
    }
  }

  return (
    <div className="flex flex-col gap-6" data-testid="imports-workspace">
      {!editable && (
        <div
          className="rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm"
          data-testid="import-locked-notice"
        >
          当前薪资月份已确认或发放，不能提交导入；请先在「核算与确认」取消确认或解锁。
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        <Button type="button" onClick={() => setWizardOpen(true)}>
          新建导入
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() => {
            void downloadTemplate()
          }}
          disabled={downloadingTemplate}
          aria-busy={downloadingTemplate || undefined}
        >
          下载模板
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() => setManualOpen(true)}
        >
          逐人手工录入
        </Button>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <AttendanceSourceCard context={context} />
        <section
          className="rounded-lg border bg-card"
          data-testid="import-input-card"
        >
          <div className="flex flex-wrap items-start justify-between gap-2 border-b px-5 py-4">
            <div>
              <h2 className="text-lg font-semibold">薪资月度输入</h2>
              <p className="mt-1 text-sm text-muted-foreground">
                当前态 + 批次审计
              </p>
            </div>
            <Badge variant="secondary">
              输入版本 v{context?.input_version ?? 0}
            </Badge>
          </div>
          <div className="space-y-4 px-5 py-4">
            <div className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
              <div>
                <div className="text-muted-foreground">当前生效批次</div>
                <div className="font-mono text-xs">
                  {active ? active.id.slice(0, 8) : "无"}
                </div>
              </div>
              <div>
                <div className="text-muted-foreground">文件</div>
                <div className="truncate font-medium">
                  {active?.file_name ?? "—"}
                </div>
              </div>
              <div>
                <div className="text-muted-foreground">行数 / 有效</div>
                <div className="font-medium">
                  {active
                    ? `${active.source_rows} / ${active.valid_records}`
                    : "—"}
                </div>
              </div>
              <div>
                <div className="text-muted-foreground">提交时间</div>
                <div className="font-medium">
                  {active?.committed_at
                    ? formatDateTimeShanghai(active.committed_at)
                    : "—"}
                </div>
              </div>
            </div>
            {active ? (
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <Badge variant="default">
                  {PAYROLL_IMPORT_BATCH_STATUS_LABELS[active.status]}
                </Badge>
                <span className="text-muted-foreground">
                  操作人 {active.operator_name ?? "—"}
                </span>
                {active.warning_records > 0 && (
                  <Badge variant="outline">警告 {active.warning_records}</Badge>
                )}
              </div>
            ) : (
              <EmptyState
                title="尚未提交薪资月度输入"
                message="新建导入或逐人手工录入后，输入版本会从 v0 开始递增。"
              />
            )}
            <p className="rounded-md border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
              文件只承载薪资自有列；考勤自有 9
              值由服务端从锁定月读取。提交只更新输入，不自动核算。
            </p>
          </div>
        </section>
      </div>

      <BatchHistory companyId={selectedCompanyId} month={month} />

      <ImportWizard
        open={wizardOpen}
        onOpenChange={setWizardOpen}
        companyId={selectedCompanyId}
        month={month}
      />
      <ManualInputDrawer
        open={manualOpen}
        onOpenChange={setManualOpen}
        companyId={selectedCompanyId}
        month={month}
        editable={editable}
      />
    </div>
  )
}
