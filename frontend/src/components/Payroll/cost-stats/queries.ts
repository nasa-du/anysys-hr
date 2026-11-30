import { useQuery } from "@tanstack/react-query"

import {
  type CostStatEmployeesPublic,
  type CostStatsPublic,
  PayrollCostStatsService,
} from "@/client"

/** Drill target: one frozen cost center row or the 未分配 row. */
export type CostDrillTarget =
  | { kind: "unassigned" }
  | { kind: "center"; costOrgId: string; costOrgName: string }

export const payrollCostStatsQueryKey = (companyId: string, month: string) =>
  ["payroll", "cost-stats", "report", companyId, month] as const

export const payrollCostDrillQueryKey = (
  companyId: string,
  month: string,
  target: CostDrillTarget | null,
  skip: number,
  limit: number,
) =>
  [
    "payroll",
    "cost-stats",
    "employees",
    companyId,
    month,
    target?.kind === "unassigned"
      ? "unassigned"
      : target?.kind === "center"
        ? target.costOrgId
        : "",
    skip,
    limit,
  ] as const

/** Frozen cost-path tree, unassigned row, and company KPIs for one month. */
export function useCostStats(companyId: string, month: string) {
  return useQuery({
    queryKey: payrollCostStatsQueryKey(companyId, month),
    queryFn: async (): Promise<CostStatsPublic> => {
      const response = await PayrollCostStatsService.readCostStats({
        query: { company_id: companyId, month },
      })
      return response.data
    },
    enabled: Boolean(companyId && month),
  })
}

/** Employees behind one cost row, using the same data source as the report. */
export function useCostStatEmployees(
  companyId: string,
  month: string,
  target: CostDrillTarget | null,
  skip: number,
  limit: number,
) {
  return useQuery({
    queryKey: payrollCostDrillQueryKey(companyId, month, target, skip, limit),
    queryFn: async (): Promise<CostStatEmployeesPublic> => {
      const response = await PayrollCostStatsService.readCostStatEmployees({
        query:
          target?.kind === "unassigned"
            ? {
                company_id: companyId,
                month,
                unassigned: true,
                skip,
                limit,
              }
            : {
                company_id: companyId,
                month,
                cost_org_id: target?.costOrgId,
                include_descendants: true,
                skip,
                limit,
              },
      })
      return response.data
    },
    enabled: Boolean(companyId && month && target),
  })
}
