import type { QueryClient } from "@tanstack/react-query"

export const compositionsQueryKey = (
  companyId: string,
  filters: { keyword: string; status: string },
) => ["payroll", "compositions", "list", companyId, filters] as const

export const compositionVersionsQueryKey = (
  companyId: string,
  compId: string,
) => ["payroll", "compositions", "versions", companyId, compId] as const

/**
 * Configuration saves invalidate the configuration views plus every monthly
 * view that exposes staleness, matching the payroll client contract.
 */
export function invalidateCompositionQueries(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: ["payroll", "compositions"] })
  void queryClient.invalidateQueries({
    queryKey: ["payroll", "config-revisions"],
  })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "months"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "results"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "checklist"] })
}
