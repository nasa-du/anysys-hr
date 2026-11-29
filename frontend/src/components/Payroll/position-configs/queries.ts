import type { QueryClient } from "@tanstack/react-query"

export const positionConfigsQueryKey = (
  companyId: string,
  filters: { keyword: string; configured: string; positionActive: string },
) => ["payroll", "position-configs", "list", companyId, filters] as const

export const positionConfigRevisionsQueryKey = (positionId: string) =>
  [
    "payroll",
    "config-revisions",
    "position_payroll_config",
    positionId,
  ] as const

export const positionConfigEmployeesQueryKey = (
  companyId: string,
  positionId: string,
) =>
  ["payroll", "position-configs", "employees", companyId, positionId] as const

/**
 * Assembly saves change which months a calculation can cover, so the monthly
 * staleness views are invalidated alongside the configuration list.
 */
export function invalidatePositionConfigQueries(
  queryClient: QueryClient,
): void {
  void queryClient.invalidateQueries({
    queryKey: ["payroll", "position-configs"],
  })
  void queryClient.invalidateQueries({
    queryKey: ["payroll", "config-revisions"],
  })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "months"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "results"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "checklist"] })
}
