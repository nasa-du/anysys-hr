import type { QueryClient } from "@tanstack/react-query"

export const workdayParamsQueryKey = (
  companyId: string,
  filters: { keyword: string; status: string },
) => ["payroll", "workday-params", "list", companyId, filters] as const

export const workdayRevisionsQueryKey = (paramId: string) =>
  ["payroll", "config-revisions", "workday_param", paramId] as const

/**
 * Configuration saves invalidate the configuration views plus every monthly
 * view that exposes staleness, matching the payroll client contract.
 */
export function invalidateWorkdayQueries(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({
    queryKey: ["payroll", "workday-params"],
  })
  void queryClient.invalidateQueries({
    queryKey: ["payroll", "config-revisions"],
  })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "months"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "results"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "checklist"] })
}
