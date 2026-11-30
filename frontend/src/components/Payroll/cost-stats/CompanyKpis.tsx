import type { CostStatsCompanyKpisPublic } from "@/client"
import { cn } from "@/lib/utils"
import { formatMoney } from "../shared/number-format"

function KpiCard({
  label,
  value,
  hint,
  testId,
  warning = false,
}: {
  label: string
  value: string
  hint: string
  testId: string
  warning?: boolean
}) {
  return (
    <div
      className={cn(
        "rounded-lg border bg-card px-4 py-3",
        warning && "border-amber-500/50",
      )}
      data-testid={testId}
    >
      <div className="text-xs text-muted-foreground">{label}</div>
      <div
        className={cn(
          "mt-1 font-mono text-xl font-semibold tabular-nums",
          warning && "text-amber-700 dark:text-amber-400",
        )}
      >
        {value}
      </div>
      <div className="mt-1 text-xs text-muted-foreground">{hint}</div>
    </div>
  )
}

/**
 * Company-level KPIs: gross including unassigned, distinct headcount, the sum
 * of root budgets, the consolidated rate (excluding unassigned), and the count
 * of cost rows in near-warning or over-budget state. There is deliberately no
 * company-level three-state.
 */
export function CompanyKpis({ kpis }: { kpis: CostStatsCompanyKpisPublic }) {
  return (
    <div
      className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5"
      data-testid="cost-stats-kpis"
    >
      <KpiCard
        label="公司应发"
        value={formatMoney(kpis.gross)}
        hint="含未分配"
        testId="cost-kpi-gross"
      />
      <KpiCard
        label="员工人数"
        value={String(kpis.headcount)}
        hint="有结果的去重员工"
        testId="cost-kpi-headcount"
      />
      <KpiCard
        label="公司预算"
        value={kpis.budget == null ? "—" : formatMoney(kpis.budget)}
        hint="根预算之和（含下级）"
        testId="cost-kpi-budget"
      />
      <KpiCard
        label="预算执行率"
        value={kpis.execution_rate == null ? "—" : `${kpis.execution_rate}%`}
        hint="按应发工资，不含未分配"
        testId="cost-kpi-rate"
      />
      <KpiCard
        label="预警成本中心"
        value={`${kpis.alert_count ?? 0} 个`}
        hint={`接近预警 ${kpis.warn_count ?? 0} · 超预算 ${kpis.over_count ?? 0}`}
        testId="cost-kpi-alerts"
        warning={(kpis.alert_count ?? 0) > 0}
      />
    </div>
  )
}
