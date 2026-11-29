import type { ColumnDef } from "@tanstack/react-table"
import { useMemo } from "react"

import type { CalcSchemePublic } from "@/client"
import {
  DataTable,
  type DataTableFeatures,
} from "@/components/Common/DataTable"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"

interface CalcSchemeTableProps {
  schemes: CalcSchemePublic[]
  selectedId: string | null
  onSelect: (scheme: CalcSchemePublic) => void
  onEdit: (scheme: CalcSchemePublic) => void
}

export function CalcSchemeTable({
  schemes,
  selectedId,
  onSelect,
  onEdit,
}: CalcSchemeTableProps) {
  const columns = useMemo<ColumnDef<DataTableFeatures, CalcSchemePublic>[]>(
    () => [
      {
        id: "scheme",
        header: "计算方案",
        cell: ({ row }) => (
          <div className="flex max-w-72 flex-col gap-0.5">
            <span className="flex items-center gap-1 font-medium">
              {row.original.calc_name}
              {selectedId === row.original.id && (
                <Badge variant="secondary" className="text-xs">
                  选中
                </Badge>
              )}
            </span>
            <code className="text-xs text-muted-foreground">
              {row.original.calc_code}
            </code>
          </div>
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
        accessorKey: "override_count",
        header: "公式覆盖",
        cell: ({ row }) => (
          <span className="tabular-nums">{row.original.override_count}</span>
        ),
      },
      {
        accessorKey: "position_count",
        header: "引用岗位",
        cell: ({ row }) => (
          <span className="tabular-nums">{row.original.position_count}</span>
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
        accessorKey: "note",
        header: "说明",
        cell: ({ row }) => (
          <span className="block max-w-56 truncate text-xs text-muted-foreground">
            {row.original.note ?? "—"}
          </span>
        ),
      },
      {
        id: "actions",
        header: () => <span className="sr-only">操作</span>,
        cell: ({ row }) => {
          const scheme = row.original
          return (
            <div className="flex justify-end gap-1">
              <Button
                variant="ghost"
                size="sm"
                onClick={(event) => {
                  event.stopPropagation()
                  onSelect(scheme)
                }}
              >
                查看
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={(event) => {
                  event.stopPropagation()
                  onEdit(scheme)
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
    <div data-testid="calc-scheme-table">
      <DataTable
        columns={columns}
        data={schemes}
        onRowClick={onSelect}
        showPagination={false}
      />
    </div>
  )
}
