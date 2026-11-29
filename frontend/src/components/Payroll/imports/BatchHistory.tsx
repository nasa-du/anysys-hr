import { useState } from "react"

import type { PayrollImportBatchPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { formatDateTimeShanghai } from "@/lib/datetime"
import {
  PAYROLL_IMPORT_BATCH_STATUS_BADGE,
  PAYROLL_IMPORT_BATCH_STATUS_LABELS,
  PAYROLL_IMPORT_SOURCE_LABELS,
  type PayrollImportBatchStatus,
} from "@/lib/payroll-enums"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import { BatchDetailDialog } from "./BatchDetailDialog"
import { useImportBatches } from "./queries"

type StatusFilter = "all" | PayrollImportBatchStatus

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: "all", label: "全部状态" },
  ...(
    Object.entries(PAYROLL_IMPORT_BATCH_STATUS_LABELS) as Array<
      [PayrollImportBatchStatus, string]
    >
  ).map(([value, label]) => ({ value, label })),
]

function shortId(value: string): string {
  return value.slice(0, 8)
}

interface BatchHistoryProps {
  companyId: string
  month: string
}

export function BatchHistory({ companyId, month }: BatchHistoryProps) {
  const [status, setStatus] = useState<StatusFilter>("all")
  const [detailId, setDetailId] = useState<string | null>(null)
  const query = useImportBatches(companyId, month, status)
  const batches = query.data?.data ?? []
  const count = query.data?.count ?? 0

  return (
    <section className="rounded-lg border bg-card" data-testid="batch-history">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b px-5 py-4">
        <div>
          <h2 className="text-lg font-semibold">导入批次</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            同一「公司 +
            月份」同时只有一个生效批次；提交无撤销，纠错以新批次覆盖。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="secondary">{count} 个批次</Badge>
          <Select
            value={status}
            onValueChange={(value) => setStatus(value as StatusFilter)}
          >
            <SelectTrigger className="w-[140px]" aria-label="批次状态筛选">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {STATUS_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {query.isLoading ? (
        <div className="px-5 py-4">
          <LoadingState rows={3} />
        </div>
      ) : query.isError ? (
        <div className="px-5 py-4">
          <ErrorState
            onRetry={() => {
              void query.refetch()
            }}
          />
        </div>
      ) : batches.length === 0 ? (
        <div className="px-5 py-4">
          <EmptyState
            title="本月尚无导入批次"
            message="新建导入并提交后会出现在这里。"
          />
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[860px] text-sm">
            <thead>
              <tr className="border-b bg-muted/40 text-left">
                <th className="px-4 py-2 font-medium">批次</th>
                <th className="px-4 py-2 font-medium">来源</th>
                <th className="px-4 py-2 font-medium">文件</th>
                <th className="px-4 py-2 font-medium">状态</th>
                <th className="px-4 py-2 text-right font-medium">行数</th>
                <th className="px-4 py-2 text-right font-medium">有效</th>
                <th className="px-4 py-2 text-right font-medium">错误</th>
                <th className="px-4 py-2 font-medium">操作人</th>
                <th className="px-4 py-2 font-medium">提交时间</th>
                <th className="px-4 py-2 font-medium">操作</th>
              </tr>
            </thead>
            <tbody>
              {batches.map((batch) => (
                <BatchRow
                  key={batch.id}
                  batch={batch}
                  onOpen={() => setDetailId(batch.id)}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <BatchDetailDialog
        batchId={detailId}
        onOpenChange={(open) => {
          if (!open) setDetailId(null)
        }}
      />
    </section>
  )
}

function BatchRow({
  batch,
  onOpen,
}: {
  batch: PayrollImportBatchPublic
  onOpen: () => void
}) {
  return (
    <tr
      className="border-b last:border-0"
      data-testid={`batch-row-${batch.id}`}
    >
      <td className="px-4 py-2 font-mono text-xs">{shortId(batch.id)}</td>
      <td className="px-4 py-2">
        {PAYROLL_IMPORT_SOURCE_LABELS[batch.source]}
      </td>
      <td className="max-w-[180px] truncate px-4 py-2">
        {batch.file_name ?? "粘贴内容"}
      </td>
      <td className="px-4 py-2">
        <Badge variant={PAYROLL_IMPORT_BATCH_STATUS_BADGE[batch.status]}>
          {PAYROLL_IMPORT_BATCH_STATUS_LABELS[batch.status]}
        </Badge>
      </td>
      <td className="px-4 py-2 text-right">{batch.source_rows}</td>
      <td className="px-4 py-2 text-right">{batch.valid_records}</td>
      <td className="px-4 py-2 text-right">{batch.error_records}</td>
      <td className="px-4 py-2">{batch.operator_name ?? "—"}</td>
      <td className="px-4 py-2">
        {batch.committed_at
          ? formatDateTimeShanghai(batch.committed_at)
          : batch.created_at
            ? formatDateTimeShanghai(batch.created_at)
            : "—"}
      </td>
      <td className="px-4 py-2">
        <button
          type="button"
          className="text-sm text-primary underline-offset-4 hover:underline"
          onClick={onOpen}
        >
          查看
        </button>
      </td>
    </tr>
  )
}
