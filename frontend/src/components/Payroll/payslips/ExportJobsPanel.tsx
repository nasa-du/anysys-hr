import { Download, RefreshCw } from "lucide-react"
import { toast } from "sonner"

import type { ExportJobPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { usePayrollMonth } from "@/contexts/PayrollMonthContext"
import { getRequestErrorMessage } from "@/lib/api-error"
import { formatDateTimeShanghai } from "@/lib/datetime"
import {
  PAYROLL_EXPORT_MODE_LABELS,
  PAYROLL_EXPORT_STATUS_BADGE,
  PAYROLL_EXPORT_STATUS_LABELS,
  PAYROLL_EXPORT_TYPE_LABELS,
} from "@/lib/payroll-enums"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import {
  type BatchExportInput,
  useCreateExportJob,
  useDownloadExport,
  useExportJobs,
} from "./exports-queries"

function batchInput(job: ExportJobPublic): BatchExportInput | null {
  if (
    (job.export_type !== "payslip_zip" &&
      job.export_type !== "payslip_merged") ||
    !job.mode
  ) {
    return null
  }
  const stored = job.filter ?? {}
  const rawIds = stored.employee_ids
  if (Array.isArray(rawIds)) {
    return {
      export_type: job.export_type,
      mode: job.mode,
      employee_ids: rawIds.map(String),
    }
  }
  const filter: NonNullable<BatchExportInput["filter"]> = {}
  if (typeof stored.dept_id === "string") filter.dept_id = stored.dept_id
  if (typeof stored.position_id === "string") {
    filter.position_id = stored.position_id
  }
  if (typeof stored.keyword === "string") filter.keyword = stored.keyword
  return {
    export_type: job.export_type,
    mode: job.mode,
    ...(Object.keys(filter).length > 0 ? { filter } : {}),
  }
}

function ProgressCell({ done, total }: { done: number; total: number }) {
  const percent =
    total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0
  return (
    <div className="min-w-28 space-y-1">
      <div className="flex justify-between text-xs text-muted-foreground">
        <span>
          {done} / {total}
        </span>
        <span>{percent}%</span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
        <div
          className="h-full rounded-full bg-primary transition-all"
          style={{ width: `${percent}%` }}
        />
      </div>
    </div>
  )
}

/**
 * 导出作业: batch job progress, 24-hour expiry, failures, and downloads. The
 * list is the unified export audit, so synchronous export records appear too;
 * only batch jobs with a live artifact offer a download.
 */
export function ExportJobsPanel({ companyId }: { companyId: string }) {
  const { month } = usePayrollMonth()
  const query = useExportJobs(companyId, month)
  const download = useDownloadExport()
  const regenerate = useCreateExportJob(companyId, month)

  const regenerateJob = (job: ExportJobPublic) => {
    const input = batchInput(job)
    if (!input) return
    regenerate.mutate(input, {
      onSuccess: () => {
        toast.success("已按原数据源和筛选重新生成导出任务")
      },
      onError: (error) => {
        toast.error(getRequestErrorMessage(error))
      },
    })
  }

  if (query.isLoading) return <LoadingState rows={4} />
  if (query.isError || !query.data) {
    return (
      <ErrorState
        onRetry={() => {
          void query.refetch()
        }}
      />
    )
  }

  const jobs = query.data.data
  const expiredCount = jobs.filter((job) => job.status === "expired").length

  if (jobs.length === 0) {
    return (
      <div data-testid="export-jobs-panel">
        <EmptyState
          title="暂无导出作业"
          message="在「工资条」页选择员工或按当前筛选创建批量导出；任务进度和 24 小时有效期会显示在这里。"
          action={
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                void query.refetch()
              }}
            >
              <RefreshCw className="mr-1 size-4" />
              刷新
            </Button>
          }
        />
      </div>
    )
  }

  return (
    <div className="space-y-4" data-testid="export-jobs-panel">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          导出记录永久保留；文件在生成完成 24 小时后过期，需重新生成。
        </p>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => {
            void query.refetch()
          }}
        >
          <RefreshCw className="mr-1 size-4" />
          刷新
        </Button>
      </div>

      {expiredCount > 0 && (
        <div
          role="status"
          data-testid="export-jobs-expired-banner"
          className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200"
        >
          有 {expiredCount} 个导出文件已过期，请重新生成。
        </div>
      )}

      <Table data-testid="export-jobs-table">
        <TableHeader>
          <TableRow>
            <TableHead>类型</TableHead>
            <TableHead>模式</TableHead>
            <TableHead>状态</TableHead>
            <TableHead>进度</TableHead>
            <TableHead>创建时间</TableHead>
            <TableHead>过期时间</TableHead>
            <TableHead className="text-right">操作</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {jobs.map((job) => {
            const batch =
              job.export_type === "payslip_zip" ||
              job.export_type === "payslip_merged"
            return (
              <TableRow key={job.id} data-testid={`export-job-${job.id}`}>
                <TableCell>
                  {PAYROLL_EXPORT_TYPE_LABELS[job.export_type] ??
                    job.export_type}
                  {batch && job.employee_count > 0 && (
                    <span className="ml-1 text-xs text-muted-foreground">
                      · {job.employee_count} 人
                    </span>
                  )}
                </TableCell>
                <TableCell>
                  {job.mode ? PAYROLL_EXPORT_MODE_LABELS[job.mode] : "—"}
                </TableCell>
                <TableCell>
                  <Badge
                    variant={PAYROLL_EXPORT_STATUS_BADGE[job.status]}
                    data-testid={`export-job-status-${job.id}`}
                  >
                    {PAYROLL_EXPORT_STATUS_LABELS[job.status] ?? job.status}
                  </Badge>
                  {job.error_message && (
                    <p className="mt-1 text-xs text-destructive">
                      {job.error_message}
                    </p>
                  )}
                </TableCell>
                <TableCell>
                  {batch ? (
                    <ProgressCell
                      done={job.progress_done}
                      total={job.progress_total}
                    />
                  ) : (
                    <span className="text-sm text-muted-foreground">—</span>
                  )}
                </TableCell>
                <TableCell className="text-sm text-muted-foreground">
                  {formatDateTimeShanghai(job.created_at)}
                </TableCell>
                <TableCell
                  className="text-sm text-muted-foreground"
                  data-testid={`export-job-expiry-${job.id}`}
                >
                  {job.expires_at
                    ? formatDateTimeShanghai(job.expires_at)
                    : "—"}
                </TableCell>
                <TableCell className="text-right">
                  {job.artifact_available ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      data-testid={`export-job-download-${job.id}`}
                      disabled={download.isPending}
                      onClick={() => {
                        download.mutate(job, {
                          onError: (error) => {
                            toast.error(
                              error instanceof Error
                                ? error.message
                                : "下载失败，请重试",
                            )
                          },
                        })
                      }}
                    >
                      <Download className="mr-1 size-4" />
                      下载
                    </Button>
                  ) : job.status === "queued" || job.status === "running" ? (
                    <span className="text-sm text-muted-foreground">
                      生成中…
                    </span>
                  ) : batch &&
                    (job.status === "expired" || job.status === "failed") ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      data-testid={`export-job-regenerate-${job.id}`}
                      disabled={regenerate.isPending}
                      onClick={() => regenerateJob(job)}
                    >
                      重新生成
                    </Button>
                  ) : batch ? (
                    <span className="text-sm text-muted-foreground">—</span>
                  ) : (
                    <span className="text-sm text-muted-foreground">
                      已记录
                    </span>
                  )}
                </TableCell>
              </TableRow>
            )
          })}
        </TableBody>
      </Table>
    </div>
  )
}
