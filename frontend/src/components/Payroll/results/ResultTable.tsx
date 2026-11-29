import { ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react"

import type {
  PayrollFieldMetaPublic,
  PayrollResultRowPublic,
  PayrollResultTotalsPublic,
} from "@/client"
import { cn } from "@/lib/utils"
import { formatPayrollValue } from "./result-format"

interface ResultTableProps {
  fields: PayrollFieldMetaPublic[]
  visibleFieldKeys: string[]
  rows: PayrollResultRowPublic[]
  totals: PayrollResultTotalsPublic
  sort: string | null | undefined
  onSort: (sort: string) => void
  onOpenRow: (row: PayrollResultRowPublic) => void
}

function sortState(sort: string | null | undefined, key: string) {
  if (!sort) return key === "employee_no" ? "asc" : null
  const descending = sort.startsWith("-")
  const current = descending ? sort.slice(1) : sort
  if (current !== key) return null
  return descending ? "desc" : "asc"
}

function SortIcon({ state }: { state: "asc" | "desc" | null }) {
  if (state === "asc") return <ArrowUp className="ml-1 inline size-3" />
  if (state === "desc") return <ArrowDown className="ml-1 inline size-3" />
  return <ArrowUpDown className="ml-1 inline size-3 opacity-40" />
}

function SortableHeader({
  label,
  sortKey,
  sort,
  onSort,
  numeric = false,
}: {
  label: string
  sortKey: string
  sort: string | null | undefined
  onSort: (sort: string) => void
  numeric?: boolean
}) {
  const state = sortState(sort, sortKey)
  return (
    <th
      className={cn("whitespace-nowrap px-2 py-2", numeric && "text-right")}
      aria-sort={
        state === "asc" ? "ascending" : state === "desc" ? "descending" : "none"
      }
    >
      <button
        type="button"
        className="inline-flex items-center hover:text-foreground"
        onClick={() => onSort(state === "asc" ? `-${sortKey}` : sortKey)}
      >
        {label}
        <SortIcon state={state} />
      </button>
    </th>
  )
}

/** Dynamic result grid; hidden fields carry values but never get a column. */
export function ResultTable({
  fields,
  visibleFieldKeys,
  rows,
  totals,
  sort,
  onSort,
  onOpenRow,
}: ResultTableProps) {
  const columns = visibleFieldKeys
    .map((key) => fields.find((field) => field.field_key === key))
    .filter((field): field is PayrollFieldMetaPublic => field !== undefined)

  return (
    <div className="overflow-x-auto rounded-md border">
      <table
        className="w-full min-w-[980px] border-collapse text-sm"
        data-testid="result-table"
      >
        <thead>
          <tr className="border-b bg-muted/40 text-left">
            <SortableHeader
              label="工号"
              sortKey="employee_no"
              sort={sort}
              onSort={onSort}
            />
            <th className="whitespace-nowrap px-2 py-2">姓名</th>
            <SortableHeader
              label="部门"
              sortKey="dept_code"
              sort={sort}
              onSort={onSort}
            />
            <SortableHeader
              label="岗位"
              sortKey="position_code"
              sort={sort}
              onSort={onSort}
            />
            <SortableHeader
              label="成本归属"
              sortKey="cost_org_code"
              sort={sort}
              onSort={onSort}
            />
            {columns.map((field) => (
              <SortableHeader
                key={field.field_key}
                label={field.label}
                sortKey={field.field_key}
                sort={sort}
                onSort={onSort}
                numeric={field.format === "money"}
              />
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td
                colSpan={5 + columns.length}
                className="px-3 py-8 text-center text-muted-foreground"
                data-testid="result-empty-row"
              >
                没有符合筛选条件的员工。
              </td>
            </tr>
          ) : (
            rows.map((row) => (
              <tr
                key={row.result_id}
                className="cursor-pointer border-b last:border-0 hover:bg-muted/40"
                data-testid={`result-row-${row.employee.employee_no}`}
                onClick={() => onOpenRow(row)}
              >
                <td className="whitespace-nowrap px-2 py-2 font-mono text-xs">
                  <button
                    type="button"
                    className="hover:underline"
                    onClick={(event) => {
                      event.stopPropagation()
                      onOpenRow(row)
                    }}
                  >
                    {row.employee.employee_no}
                  </button>
                </td>
                <td className="whitespace-nowrap px-2 py-2">
                  {row.employee.employee_name}
                </td>
                <td className="whitespace-nowrap px-2 py-2">
                  {row.attribution.dept_name}
                </td>
                <td className="whitespace-nowrap px-2 py-2">
                  {row.attribution.position_name}
                </td>
                <td className="whitespace-nowrap px-2 py-2">
                  {row.attribution.cost_org_name ?? (
                    <span className="text-muted-foreground">未分配</span>
                  )}
                </td>
                {columns.map((field) => (
                  <td
                    key={field.field_key}
                    className={cn(
                      "whitespace-nowrap px-2 py-2 tabular-nums",
                      field.format === "money" && "text-right",
                    )}
                    data-testid={`result-cell-${row.employee.employee_no}-${field.field_key}`}
                  >
                    {formatPayrollValue(
                      row.values?.[field.field_key],
                      field.format,
                    )}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
        {rows.length > 0 && (
          <tfoot>
            <tr
              className="border-t bg-muted/30 font-medium"
              data-testid="result-totals-row"
            >
              <td className="whitespace-nowrap px-2 py-2" colSpan={5}>
                合计 · {totals.employee_count} 人
              </td>
              {columns.map((field) => (
                <td
                  key={field.field_key}
                  className={cn(
                    "whitespace-nowrap px-2 py-2 tabular-nums",
                    field.format === "money" && "text-right",
                  )}
                  data-testid={`result-total-${field.field_key}`}
                >
                  {formatPayrollValue(
                    totals.values?.[field.field_key],
                    field.format,
                  )}
                </td>
              ))}
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  )
}
