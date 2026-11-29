import type { QueryClient } from "@tanstack/react-query"

export const globalParamsQueryKey = (filters: {
  keyword: string
  category: string
  valueType: string
  status: string
}) => ["payroll", "global-params", "list", filters] as const

export const globalCategoriesQueryKey = () =>
  ["payroll", "global-params", "categories"] as const

export const globalRevisionsQueryKey = (paramId: string) =>
  ["payroll", "config-revisions", "payroll_global_param", paramId] as const

/**
 * Configuration saves invalidate the configuration views plus every monthly
 * view that exposes staleness, matching the payroll client contract.
 */
export function invalidateGlobalQueries(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: ["payroll", "global-params"] })
  void queryClient.invalidateQueries({
    queryKey: ["payroll", "config-revisions"],
  })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "months"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "results"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "checklist"] })
}
