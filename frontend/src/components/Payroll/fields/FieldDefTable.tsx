import type { ColumnDef } from "@tanstack/react-table"
import { useMemo } from "react"

import type { FieldDefPublic } from "@/client"
import {
  DataTable,
  type DataTableFeatures,
} from "@/components/Common/DataTable"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  SALARY_FIELD_CALC_MODE_LABELS,
  SALARY_FIELD_CATEGORY_LABELS,
  SALARY_FIELD_FORMAT_LABELS,
} from "@/lib/payroll-enums"

interface FieldDefTableProps {
  fields: FieldDefPublic[]
  selectedId: string | null
  onSelect: (field: FieldDefPublic) => void
  onEdit: (field: FieldDefPublic) => void
}

export function FieldDefTable({
  fields,
  selectedId,
  onSelect,
  onEdit,
}: FieldDefTableProps) {
  const columns = useMemo<ColumnDef<DataTableFeatures, FieldDefPublic>[]>(
    () => [
      {
        id: "field",
        header: "字段",
        cell: ({ row }) => (
          <div className="flex max-w-72 flex-col gap-0.5">
            <span className="flex items-center gap-1 font-medium">
              {row.original.label}
              {selectedId === row.original.id && (
                <Badge variant="secondary" className="text-xs">
                  选中
                </Badge>
              )}
              {row.original.is_system ? (
                <Badge variant="outline" className="text-[10px]">
                  系统
                </Badge>
              ) : (
                <Badge variant="secondary" className="text-[10px]">
                  自定义
                </Badge>
              )}
            </span>
            <code className="text-xs text-muted-foreground">
              {row.original.field_key}
            </code>
          </div>
        ),
      },
      {
        accessorKey: "category",
        header: "类别",
        cell: ({ row }) => (
          <Badge variant="outline">
            {SALARY_FIELD_CATEGORY_LABELS[row.original.category]}
          </Badge>
        ),
      },
      {
        accessorKey: "calc_mode",
        header: "方式",
        cell: ({ row }) => (
          <span className="text-sm">
            {SALARY_FIELD_CALC_MODE_LABELS[row.original.calc_mode]}
          </span>
        ),
      },
      {
        id: "source",
        header: "来源键",
        cell: ({ row }) => (
          <code className="text-xs text-muted-foreground">
            {row.original.source_key ?? "—"}
          </code>
        ),
      },
      {
        accessorKey: "format",
        header: "格式",
        cell: ({ row }) => (
          <span className="text-xs">
            {SALARY_FIELD_FORMAT_LABELS[row.original.format]}
          </span>
        ),
      },
      {
        accessorKey: "display_order",
        header: "顺序",
        cell: ({ row }) => (
          <span className="tabular-nums">{row.original.display_order}</span>
        ),
      },
      {
        accessorKey: "visible",
        header: "显示",
        cell: ({ row }) => (
          <Badge variant={row.original.visible ? "default" : "secondary"}>
            {row.original.visible ? "显示" : "隐藏"}
          </Badge>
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
        id: "revision",
        header: "修订",
        cell: ({ row }) => (
          <span className="text-xs text-muted-foreground tabular-nums">
            r{row.original.revision_no}
          </span>
        ),
      },
      {
        id: "actions",
        header: () => <span className="sr-only">操作</span>,
        cell: ({ row }) => {
          const field = row.original
          return (
            <div className="flex justify-end gap-1">
              <Button
                variant="ghost"
                size="sm"
                onClick={(event) => {
                  event.stopPropagation()
                  onSelect(field)
                }}
              >
                查看
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={(event) => {
                  event.stopPropagation()
                  onEdit(field)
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
    <div data-testid="field-def-table">
      <DataTable
        columns={columns}
        data={fields}
        onRowClick={onSelect}
        showPagination={false}
      />
    </div>
  )
}
