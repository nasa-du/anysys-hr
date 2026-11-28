import type { ColumnDef } from "@tanstack/react-table"
import { useMemo } from "react"

import type { CompositionPublic } from "@/client"
import {
  DataTable,
  type DataTableFeatures,
} from "@/components/Common/DataTable"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { formatDateTimeShanghai } from "@/lib/datetime"
import { formatMoney } from "./composition-money"

interface CompositionTableProps {
  compositions: CompositionPublic[]
  selectedId: string | null
  onSelect: (composition: CompositionPublic) => void
  onNewVersion: (composition: CompositionPublic) => void
  onEdit: (composition: CompositionPublic) => void
}

export function CompositionTable({
  compositions,
  selectedId,
  onSelect,
  onNewVersion,
  onEdit,
}: CompositionTableProps) {
  const columns = useMemo<ColumnDef<DataTableFeatures, CompositionPublic>[]>(
    () => [
      {
        accessorKey: "comp_code",
        header: "编码",
        cell: ({ row }) => (
          <button
            type="button"
            className="font-mono text-sm font-medium text-primary hover:underline"
            onClick={(event) => {
              event.stopPropagation()
              onSelect(row.original)
            }}
          >
            {row.original.comp_code}
          </button>
        ),
      },
      {
        accessorKey: "comp_name",
        header: "名称",
        cell: ({ row }) => (
          <div className="flex max-w-56 flex-col gap-1">
            <span className="font-medium">{row.original.comp_name}</span>
            {row.original.note && (
              <span className="truncate text-xs text-muted-foreground">
                {row.original.note}
              </span>
            )}
          </div>
        ),
      },
      {
        id: "current_version",
        header: "当前版本",
        cell: ({ row }) => (
          <div className="flex flex-col gap-1">
            <div className="flex items-center gap-1">
              <Badge variant="outline" className="w-fit">
                v{row.original.current_version.version_no}
              </Badge>
              {selectedId === row.original.id && (
                <Badge variant="secondary" className="w-fit text-xs">
                  选中
                </Badge>
              )}
            </div>
            <span className="text-xs text-muted-foreground">
              共 {row.original.version_count} 个版本
            </span>
          </div>
        ),
      },
      {
        id: "total_package",
        header: "金额合计",
        cell: ({ row }) => (
          <span className="whitespace-nowrap text-right font-medium tabular-nums">
            {formatMoney(row.original.current_version.total_package)}
          </span>
        ),
      },
      {
        id: "positions",
        header: "使用岗位",
        cell: ({ row }) => {
          const positions = row.original.positions
          if (positions.length === 0) {
            return <span className="text-muted-foreground">未使用</span>
          }
          return (
            <div className="flex max-w-60 flex-wrap gap-1">
              {positions.map((position) => (
                <Badge
                  key={position.id}
                  variant="secondary"
                  className="text-xs"
                >
                  {position.position_name}
                </Badge>
              ))}
            </div>
          )
        },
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
          const composition = row.original
          return (
            <div className="flex justify-end gap-1">
              <Button
                variant="ghost"
                size="sm"
                onClick={(event) => {
                  event.stopPropagation()
                  onSelect(composition)
                }}
              >
                查看
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={(event) => {
                  event.stopPropagation()
                  onNewVersion(composition)
                }}
              >
                新版本
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={(event) => {
                  event.stopPropagation()
                  onEdit(composition)
                }}
              >
                编辑
              </Button>
            </div>
          )
        },
      },
    ],
    [onEdit, onNewVersion, onSelect, selectedId],
  )

  return (
    <div data-testid="composition-table">
      <DataTable
        columns={columns}
        data={compositions}
        onRowClick={onSelect}
        showPagination={false}
      />
    </div>
  )
}
