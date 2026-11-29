import type { ColumnDef } from "@tanstack/react-table"
import { useMemo } from "react"

import type {
  PositionConfigPublic,
  PositionConfigReferencePublic,
} from "@/client"
import {
  DataTable,
  type DataTableFeatures,
} from "@/components/Common/DataTable"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

function ReferenceCell({
  reference,
}: {
  reference?: PositionConfigReferencePublic | null
}) {
  if (!reference) {
    return <span className="text-sm text-muted-foreground">—</span>
  }
  return (
    <div className="flex max-w-44 flex-col gap-0.5">
      <span className="font-mono text-xs font-medium">{reference.code}</span>
      <span className="truncate text-xs text-muted-foreground">
        {reference.name}
      </span>
      {!reference.is_active && (
        <Badge variant="destructive" className="w-fit text-[10px]">
          引用已停用
        </Badge>
      )}
    </div>
  )
}

interface PositionConfigTableProps {
  positions: PositionConfigPublic[]
  onAssemble: (position: PositionConfigPublic) => void
  onPreview: (position: PositionConfigPublic) => void
  onDelete: (position: PositionConfigPublic) => void
}

export function PositionConfigTable({
  positions,
  onAssemble,
  onPreview,
  onDelete,
}: PositionConfigTableProps) {
  const columns = useMemo<ColumnDef<DataTableFeatures, PositionConfigPublic>[]>(
    () => [
      {
        id: "position",
        header: "岗位",
        cell: ({ row }) => {
          const position = row.original
          return (
            <div
              className="flex max-w-52 flex-col gap-1"
              data-testid={`position-config-row-${position.position_code}`}
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-mono text-xs font-medium text-primary">
                  {position.position_code}
                </span>
                {position.configured ? (
                  <Badge variant="secondary" className="text-xs">
                    已装配
                  </Badge>
                ) : (
                  <Badge
                    variant="outline"
                    className={cn(
                      "border-amber-500 text-xs text-amber-700",
                      "dark:border-amber-400 dark:text-amber-300",
                    )}
                  >
                    未装配
                  </Badge>
                )}
                {!position.position_is_active && (
                  <Badge variant="outline" className="text-xs">
                    岗位停用
                  </Badge>
                )}
              </div>
              <span className="font-medium">{position.position_name}</span>
              {position.note && (
                <span className="truncate text-xs text-muted-foreground">
                  {position.note}
                </span>
              )}
            </div>
          )
        },
      },
      {
        id: "employee_count",
        header: "员工数",
        cell: ({ row }) => (
          <span
            className={cn(
              "whitespace-nowrap text-right tabular-nums",
              !row.original.configured &&
                row.original.employee_count > 0 &&
                "font-semibold text-amber-700 dark:text-amber-300",
            )}
            data-testid={`position-employee-count-${row.original.position_code}`}
          >
            {row.original.employee_count}
          </span>
        ),
      },
      {
        id: "composition",
        header: "薪资构成",
        cell: ({ row }) => (
          <ReferenceCell reference={row.original.composition} />
        ),
      },
      {
        id: "calc_scheme",
        header: "计算方案",
        cell: ({ row }) => (
          <ReferenceCell reference={row.original.calc_scheme} />
        ),
      },
      {
        id: "workday_param",
        header: "工作日参数",
        cell: ({ row }) => (
          <ReferenceCell reference={row.original.workday_param} />
        ),
      },
      {
        id: "revision_no",
        header: "修订",
        cell: ({ row }) =>
          (row.original.revision_no ?? 0) > 0 ? (
            <span className="whitespace-nowrap text-xs text-muted-foreground">
              r{row.original.revision_no}
            </span>
          ) : (
            <span className="text-xs text-muted-foreground">—</span>
          ),
      },
      {
        id: "actions",
        header: () => <span className="sr-only">操作</span>,
        cell: ({ row }) => {
          const position = row.original
          return (
            <div
              className="flex justify-end gap-1"
              data-testid={`position-config-actions-${position.position_code}`}
            >
              <Button
                variant="ghost"
                size="sm"
                onClick={(event) => {
                  event.stopPropagation()
                  onAssemble(position)
                }}
              >
                {position.configured ? "编辑装配" : "装配"}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={(event) => {
                  event.stopPropagation()
                  onPreview(position)
                }}
              >
                展开员工
              </Button>
              {position.configured && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:text-destructive"
                  onClick={(event) => {
                    event.stopPropagation()
                    onDelete(position)
                  }}
                >
                  删除装配
                </Button>
              )}
            </div>
          )
        },
      },
    ],
    [onAssemble, onDelete, onPreview],
  )

  return (
    <div data-testid="position-config-table">
      <DataTable
        columns={columns}
        data={positions}
        onRowClick={onPreview}
        showPagination={false}
      />
    </div>
  )
}
