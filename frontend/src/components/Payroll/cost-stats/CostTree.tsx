import type {
  CostStatsCompanyKpisPublic,
  CostStatsRowPublic,
  CostStatsUnassignedPublic,
} from "@/client"
import { Badge } from "@/components/ui/badge"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { formatMoney } from "../shared/number-format"
import { BudgetStateBadge } from "./BudgetState"
import type { CostDrillTarget } from "./queries"

interface CostTreeProps {
  rows: CostStatsRowPublic[]
  unassigned: CostStatsUnassignedPublic | null
  kpis: CostStatsCompanyKpisPublic
  onDrill: (target: CostDrillTarget) => void
}

export const COST_TABLE_COLUMNS = 9

/** Column headers shared by the populated tree and the no-run empty table. */
export function CostTableHead() {
  return (
    <TableHeader>
      <TableRow>
        <TableHead>成本中心</TableHead>
        <TableHead className="text-right">人数</TableHead>
        <TableHead className="text-right">应发</TableHead>
        <TableHead className="text-right">本期社保</TableHead>
        <TableHead className="text-right">本期个税</TableHead>
        <TableHead className="text-right">实发</TableHead>
        <TableHead className="text-right">月度预算（含下级）</TableHead>
        <TableHead className="text-right">执行率</TableHead>
        <TableHead>状态</TableHead>
      </TableRow>
    </TableHeader>
  )
}

function MoneyCell({ value }: { value: string }) {
  return (
    <TableCell className="text-right tabular-nums">
      {formatMoney(value)}
    </TableCell>
  )
}

function budgetLabel(row: CostStatsRowPublic): string {
  if (row.budget == null || Number(row.budget) === 0) return "—"
  return formatMoney(row.budget)
}

function rateLabel(row: CostStatsRowPublic): string {
  return row.execution_rate == null ? "—" : `${row.execution_rate}%`
}

/**
 * Frozen cost-path tree with inclusive roll-up, the 未分配 row last, and the
 * current budget / three-state per row. Every row drills into its employees.
 */
export function CostTree({ rows, unassigned, kpis, onDrill }: CostTreeProps) {
  return (
    <div className="rounded-lg border bg-card">
      <div className="overflow-x-auto">
        <Table className="min-w-[1040px]" data-testid="cost-stats-table">
          <CostTableHead />
          <TableBody>
            {rows.map((row) => (
              <TableRow
                key={row.cost_org_id}
                className="cursor-pointer"
                data-testid={`cost-row-${row.cost_org_code}`}
                onClick={() =>
                  onDrill({
                    kind: "center",
                    costOrgId: row.cost_org_id,
                    costOrgName: row.cost_org_name,
                  })
                }
              >
                <TableCell className="whitespace-nowrap">
                  <span
                    className="inline-flex flex-wrap items-center gap-1"
                    style={{ paddingLeft: `${(row.level - 1) * 20}px` }}
                  >
                    <button
                      type="button"
                      className="font-medium hover:underline"
                      aria-label={`下钻 ${row.cost_org_name}`}
                      data-testid={`cost-drill-${row.cost_org_code}`}
                      onClick={(event) => {
                        event.stopPropagation()
                        onDrill({
                          kind: "center",
                          costOrgId: row.cost_org_id,
                          costOrgName: row.cost_org_name,
                        })
                      }}
                    >
                      {row.cost_org_name}
                    </button>
                    <span className="font-mono text-xs text-muted-foreground">
                      {row.cost_org_code}
                    </span>
                    {row.is_deleted && <Badge variant="outline">已删除</Badge>}
                    {!row.is_active && !row.is_deleted && (
                      <Badge variant="outline">停用</Badge>
                    )}
                    {row.budget_uncovered && (
                      <Badge
                        variant="outline"
                        className="border-amber-500/50 text-amber-700 dark:text-amber-400"
                      >
                        预算未覆盖该根
                      </Badge>
                    )}
                  </span>
                </TableCell>
                <TableCell
                  className="text-right tabular-nums"
                  data-testid={`cost-headcount-${row.cost_org_code}`}
                >
                  {row.headcount === 0 ? "—" : row.headcount}
                </TableCell>
                <MoneyCell value={row.gross} />
                <MoneyCell value={row.social_this} />
                <MoneyCell value={row.tax} />
                <MoneyCell value={row.net} />
                <TableCell className="text-right tabular-nums">
                  {budgetLabel(row)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {rateLabel(row)}
                </TableCell>
                <TableCell>
                  <BudgetStateBadge
                    status={row.status}
                    testId={`cost-budget-${row.cost_org_code}`}
                  />
                </TableCell>
              </TableRow>
            ))}

            {unassigned && (
              <TableRow
                className="cursor-pointer bg-muted/20"
                data-testid="cost-row-unassigned"
                onClick={() => onDrill({ kind: "unassigned" })}
              >
                <TableCell>
                  <button
                    type="button"
                    className="font-medium hover:underline"
                    aria-label="下钻 未分配"
                    data-testid="cost-drill-unassigned"
                    onClick={(event) => {
                      event.stopPropagation()
                      onDrill({ kind: "unassigned" })
                    }}
                  >
                    未分配
                  </button>
                  <span className="ml-2 text-xs text-muted-foreground">
                    无成本中心归属
                  </span>
                </TableCell>
                <TableCell
                  className="text-right tabular-nums"
                  data-testid="cost-headcount-unassigned"
                >
                  {unassigned.headcount === 0 ? "—" : unassigned.headcount}
                </TableCell>
                <MoneyCell value={unassigned.gross} />
                <MoneyCell value={unassigned.social_this} />
                <MoneyCell value={unassigned.tax} />
                <MoneyCell value={unassigned.net} />
                <TableCell className="text-right text-muted-foreground">
                  —
                </TableCell>
                <TableCell className="text-right text-muted-foreground">
                  不计预算
                </TableCell>
                <TableCell>
                  <Badge
                    variant="outline"
                    data-testid="cost-budget-unassigned"
                    data-status="unassigned"
                  >
                    未分配
                  </Badge>
                </TableCell>
              </TableRow>
            )}

            <TableRow
              className="border-t bg-muted/40 font-semibold"
              data-testid="cost-stats-total"
            >
              <TableCell>公司合计</TableCell>
              <TableCell
                className="text-right tabular-nums"
                data-testid="cost-stats-total-headcount"
              >
                {kpis.headcount}
              </TableCell>
              <MoneyCell value={kpis.gross} />
              <MoneyCell value={kpis.social_this} />
              <MoneyCell value={kpis.tax} />
              <MoneyCell value={kpis.net} />
              <TableCell className="text-right tabular-nums">
                {kpis.budget == null ? "—" : formatMoney(kpis.budget)}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {kpis.execution_rate == null ? "—" : `${kpis.execution_rate}%`}
              </TableCell>
              <TableCell className="text-xs text-muted-foreground">
                不设公司级三态
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
      </div>
      <div
        className="space-y-1 border-t px-4 py-3 text-xs text-muted-foreground"
        data-testid="cost-budget-note"
      >
        <p>
          月度预算（含下级）：父预算覆盖整个子树，子预算仅作分解参考，父子预算不相加；公司预算为当前全部根成本中心预算之和（停用且无结果的根仍计入）。预算为当前配置，对任意月份生效。
        </p>
        <p>
          未分配支出计入公司合计与人数，但不参与任何成本中心预算或预警；公司执行率不含未分配。
        </p>
      </div>
    </div>
  )
}
