import type { ColumnDef } from "@tanstack/react-table"
import { useMemo } from "react"

import type { WorkdayParamPublic } from "@/client"
import {
  DataTable,
  type DataTableFeatures,
} from "@/components/Common/DataTable"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { formatDateTimeShanghai } from "@/lib/datetime"
import { UsagePositions } from "../compositions/UsagePositions"
import { formatDecimal, formatMoney } from "../shared/number-format"

interface WorkdayParamTableProps {
  params: WorkdayParamPublic[]
  selectedId: string | null
  onSelect: (param: WorkdayParamPublic) => void
  onEdit: (param: WorkdayParamPublic) => void
}

export function WorkdayParamTable({
  params,
  selectedId,
  onSelect,
  onEdit,
}: WorkdayParamTableProps) {
  const columns = useMemo<ColumnDef<DataTableFeatures, WorkdayParamPublic>[]>(
    () => [
      {
        accessorKey: "workday_code",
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
            {row.original.workday_code}
          </button>
        ),
      },
      {
        accessorKey: "workday_name",
        header: "名称",
        cell: ({ row }) => (
          <div className="flex max-w-56 flex-col gap-1">
            <span className="font-medium">{row.original.workday_name}</span>
            {selectedId === row.original.id && (
              <Badge variant="secondary" className="w-fit text-xs">
                选中
              </Badge>
            )}
            {row.original.note && (
              <span className="truncate text-xs text-muted-foreground">
                {row.original.note}
              </span>
            )}
          </div>
        ),
      },
      {
        id: "avg_pay_days",
        header: "计薪天数",
        cell: ({ row }) => (
          <span className="whitespace-nowrap text-right tabular-nums">
            {formatDecimal(row.original.avg_pay_days)}
          </span>
        ),
      },
      {
        id: "work_hours",
        header: "日工时",
        cell: ({ row }) => (
          <span className="whitespace-nowrap text-right tabular-nums">
            {formatDecimal(row.original.work_hours)} h
          </span>
        ),
      },
      {
        id: "ot_multipliers",
        header: "加班倍数",
        cell: ({ row }) => (
          <span className="whitespace-nowrap tabular-nums">
            {formatDecimal(row.original.ot_mult_weekday)} /{" "}
            {formatDecimal(row.original.ot_mult_weekend)} /{" "}
            {formatDecimal(row.original.ot_mult_holiday)}
          </span>
        ),
      },
      {
        id: "min_wage",
        header: "最低工资",
        cell: ({ row }) => (
          <span className="whitespace-nowrap text-right tabular-nums">
            {formatMoney(row.original.min_wage)}
          </span>
        ),
      },
      {
        id: "positions",
        header: "使用岗位",
        cell: ({ row }) => (
          <UsagePositions
            positions={row.original.positions}
            emptyLabel="未使用"
            compact
            className="max-w-60"
          />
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
    <div data-testid="workday-param-table">
      <DataTable
        columns={columns}
        data={params}
        onRowClick={onSelect}
        showPagination={false}
      />
    </div>
  )
}
