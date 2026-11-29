import type { ColumnDef } from "@tanstack/react-table"
import { useMemo } from "react"

import type { GlobalParamPublic } from "@/client"
import {
  DataTable,
  type DataTableFeatures,
} from "@/components/Common/DataTable"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { formatDateTimeShanghai } from "@/lib/datetime"

interface GlobalParamTableProps {
  params: GlobalParamPublic[]
  selectedId: string | null
  onSelect: (param: GlobalParamPublic) => void
  onEdit: (param: GlobalParamPublic) => void
}

function valueText(param: GlobalParamPublic): string {
  if (param.value_type === "number") return param.numeric_value ?? ""
  return JSON.stringify(param.json_value ?? null)
}

export function GlobalParamTable({
  params,
  selectedId,
  onSelect,
  onEdit,
}: GlobalParamTableProps) {
  const columns = useMemo<ColumnDef<DataTableFeatures, GlobalParamPublic>[]>(
    () => [
      {
        id: "param",
        header: "参数",
        cell: ({ row }) => (
          <div className="flex max-w-64 flex-col gap-0.5">
            <span className="flex items-center gap-1 font-medium">
              {row.original.label}
              {selectedId === row.original.id && (
                <Badge variant="secondary" className="text-xs">
                  选中
                </Badge>
              )}
            </span>
            <code className="text-xs text-muted-foreground">
              {row.original.key}
            </code>
          </div>
        ),
      },
      {
        accessorKey: "category",
        header: "分组",
        cell: ({ row }) => (
          <Badge variant="outline" className="font-mono text-xs">
            {row.original.category}
          </Badge>
        ),
      },
      {
        accessorKey: "value_type",
        header: "类型",
        cell: ({ row }) => (
          <Badge
            variant={
              row.original.value_type === "number" ? "default" : "secondary"
            }
          >
            {row.original.value_type === "number" ? "数值" : "JSON"}
          </Badge>
        ),
      },
      {
        id: "value",
        header: "值",
        cell: ({ row }) => (
          <code className="block max-w-72 truncate text-sm tabular-nums">
            {valueText(row.original)}
          </code>
        ),
      },
      {
        accessorKey: "note",
        header: "说明",
        cell: ({ row }) => (
          <span className="block max-w-56 truncate text-xs text-muted-foreground">
            {row.original.note ?? "—"}
          </span>
        ),
      },
      {
        accessorKey: "is_active",
        header: "状态",
        cell: ({ row }) => (
          <Badge variant={row.original.is_active ? "default" : "secondary"}>
            {row.original.is_active ? "启用" : "停用"}
          </Badge>
        ),
      },
      {
        accessorKey: "updated_at",
        header: "最近更新",
        cell: ({ row }) => (
          <span className="whitespace-nowrap text-xs text-muted-foreground">
            {formatDateTimeShanghai(row.original.updated_at)}
          </span>
        ),
      },
      {
        id: "actions",
        header: () => <span className="sr-only">操作</span>,
        cell: ({ row }) => {
          const param = row.original
          return (
            <div className="flex justify-end gap-1">
              <Button
                variant="ghost"
                size="sm"
                onClick={(event) => {
                  event.stopPropagation()
                  onSelect(param)
                }}
              >
                查看
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={(event) => {
                  event.stopPropagation()
                  onEdit(param)
                }}
              >
                编辑
              </Button>
            </div>
          )
        },
      },
    ],
    [onEdit, onSelect, selectedId],
  )

  return (
    <div data-testid="global-param-table">
      <DataTable
        columns={columns}
        data={params}
        onRowClick={onSelect}
        showPagination={false}
      />
    </div>
  )
}
