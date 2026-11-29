import type { FieldDefPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { LoadingButton } from "@/components/ui/loading-button"
import useCustomToast from "@/hooks/useCustomToast"
import { getErrorMessage } from "@/lib/api-error"
import { formatDateTimeShanghai } from "@/lib/datetime"
import {
  PAYROLL_IMPORT_BATCH_STATUS_BADGE,
  PAYROLL_IMPORT_BATCH_STATUS_LABELS,
  PAYROLL_IMPORT_ROW_STATUS_LABELS,
  PAYROLL_IMPORT_SOURCE_LABELS,
} from "@/lib/payroll-enums"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import {
  useDiscardImport,
  useImportableFieldDefs,
  useImportBatch,
  useImportBatchRows,
} from "./queries"

interface BatchDetailDialogProps {
  batchId: string | null
  onOpenChange: (open: boolean) => void
}

export function BatchDetailDialog({
  batchId,
  onOpenChange,
}: BatchDetailDialogProps) {
  const { showErrorToast, showSuccessToast } = useCustomToast()
  const batchQuery = useImportBatch(batchId)
  const rowsQuery = useImportBatchRows(
    batchId,
    { status: "all", severity: "all" },
    0,
    100,
  )
  const fieldsQuery = useImportableFieldDefs()
  const discardMutation = useDiscardImport()
  const batch = batchQuery.data
  const rows = rowsQuery.data?.data ?? []
  const fields = fieldsQuery.data ?? []

  const discard = async () => {
    if (!batch) return
    try {
      await discardMutation.mutateAsync(batch.id)
      showSuccessToast("预览批次已丢弃。")
      onOpenChange(false)
    } catch (error) {
      showErrorToast(getErrorMessage(error))
    }
  }

  return (
    <Dialog open={batchId !== null} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-h-[90vh] overflow-y-auto sm:max-w-4xl"
        data-testid="batch-detail-dialog"
      >
        <DialogHeader>
          <DialogTitle>批次详情</DialogTitle>
          <DialogDescription>
            {batch
              ? `${batch.month} · ${PAYROLL_IMPORT_SOURCE_LABELS[batch.source]} · ${
                  batch.file_name ?? "粘贴内容"
                }`
              : "加载批次中"}
          </DialogDescription>
        </DialogHeader>

        {batchQuery.isLoading ? (
          <LoadingState rows={3} />
        ) : batchQuery.isError ? (
          <ErrorState
            onRetry={() => {
              void batchQuery.refetch()
            }}
          />
        ) : !batch ? (
          <EmptyState title="批次不存在" message="请刷新批次历史后重试。" />
        ) : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={PAYROLL_IMPORT_BATCH_STATUS_BADGE[batch.status]}>
                {PAYROLL_IMPORT_BATCH_STATUS_LABELS[batch.status]}
              </Badge>
              <span className="text-sm">
                有效 {batch.valid_records} · 错误 {batch.error_records} · 警告{" "}
                {batch.warning_records}
              </span>
              <span className="text-sm text-muted-foreground">
                操作人 {batch.operator_name ?? "—"}
              </span>
              <span className="text-sm text-muted-foreground">
                提交{" "}
                {batch.committed_at
                  ? formatDateTimeShanghai(batch.committed_at)
                  : "—"}
              </span>
              {batch.expires_at && batch.status === "preview" && (
                <span className="text-sm text-amber-600">
                  预览有效至 {formatDateTimeShanghai(batch.expires_at)}
                </span>
              )}
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <section className="rounded-md border p-3">
                <h3 className="mb-2 text-sm font-semibold">列映射</h3>
                <div className="space-y-1 text-sm">
                  {Object.entries(batch.column_mapping ?? {}).map(
                    ([field, column]) => (
                      <div key={field} className="flex justify-between gap-2">
                        <span className="text-muted-foreground">
                          {fieldLabel(fields, field)}
                        </span>
                        <span className="font-mono text-xs">{`${column}`}</span>
                      </div>
                    ),
                  )}
                </div>
              </section>
              <section className="rounded-md border p-3">
                <h3 className="mb-2 text-sm font-semibold">已忽略列</h3>
                {batch.ignored_columns.length === 0 ? (
                  <p className="text-sm text-muted-foreground">无</p>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {batch.ignored_columns.map((item) => (
                      <Badge key={item.column} variant="outline">
                        {item.column}
                      </Badge>
                    ))}
                  </div>
                )}
              </section>
            </div>

            <section className="space-y-2">
              <h3 className="text-sm font-semibold">
                行结果（先显示前 100 条）
              </h3>
              {rowsQuery.isLoading ? (
                <LoadingState rows={2} />
              ) : rowsQuery.isError ? (
                <ErrorState
                  onRetry={() => {
                    void rowsQuery.refetch()
                  }}
                />
              ) : rows.length === 0 ? (
                <EmptyState
                  title="没有行记录"
                  message="该批次没有解析出的数据行。"
                />
              ) : (
                <div className="max-h-72 overflow-auto rounded-md border">
                  <table className="w-full min-w-[560px] text-sm">
                    <thead className="sticky top-0 bg-muted/80">
                      <tr className="border-b text-left">
                        <th className="px-2 py-2">行</th>
                        <th className="px-2 py-2">工号</th>
                        <th className="px-2 py-2">姓名</th>
                        <th className="px-2 py-2">状态</th>
                        <th className="px-2 py-2">说明</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((row) => (
                        <tr key={row.id} className="border-b last:border-0">
                          <td className="px-2 py-2 font-mono text-xs">
                            {row.source_row_number}
                          </td>
                          <td className="px-2 py-2">
                            {row.employee_no ?? row.employee_no_raw ?? "—"}
                          </td>
                          <td className="px-2 py-2">
                            {row.employee_name ?? "—"}
                          </td>
                          <td className="px-2 py-2">
                            <Badge
                              variant={
                                row.status === "error"
                                  ? "destructive"
                                  : "secondary"
                              }
                            >
                              {PAYROLL_IMPORT_ROW_STATUS_LABELS[row.status]}
                            </Badge>
                          </td>
                          <td className="px-2 py-2">
                            {row.error_message && (
                              <span className="text-destructive">
                                {row.error_message}
                              </span>
                            )}
                            {row.warnings.length > 0 && (
                              <div className="space-y-0.5 text-xs text-muted-foreground">
                                {row.warnings.map((warning) => (
                                  <div key={`${row.id}-${warning.code}`}>
                                    {warning.code} · {warning.message}
                                  </div>
                                ))}
                              </div>
                            )}
                            {!row.error_message &&
                              row.warnings.length === 0 &&
                              "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {batch.status === "preview" && (
              <div className="flex justify-end gap-2 border-t pt-3">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => onOpenChange(false)}
                >
                  关闭
                </Button>
                <LoadingButton
                  type="button"
                  variant="destructive"
                  loading={discardMutation.isPending}
                  onClick={() => {
                    void discard()
                  }}
                >
                  丢弃预览
                </LoadingButton>
              </div>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

function fieldLabel(fields: FieldDefPublic[], fieldKey: string): string {
  return fields.find((field) => field.field_key === fieldKey)?.label ?? fieldKey
}
