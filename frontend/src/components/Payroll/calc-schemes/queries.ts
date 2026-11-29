import type { QueryClient } from "@tanstack/react-query"

export const calcSchemesQueryKey = (
  companyId: string,
  filters: { keyword: string; status: string },
) => ["payroll", "calc-schemes", "list", companyId, filters] as const

export const calcSchemeFormulasQueryKey = (schemeId: string) =>
  ["payroll", "calc-schemes", "formulas", schemeId] as const

export const calcSchemeRevisionsQueryKey = (schemeId: string) =>
  ["payroll", "config-revisions", "calc_scheme", schemeId] as const

/**
 * Configuration saves invalidate the scheme views plus every monthly view
 * that exposes staleness, matching the payroll client contract.
 */
export function invalidateSchemeQueries(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: ["payroll", "calc-schemes"] })
  void queryClient.invalidateQueries({
    queryKey: ["payroll", "config-revisions"],
  })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "months"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "results"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "checklist"] })
  void queryClient.invalidateQueries({
    queryKey: ["payroll", "formula-trial"],
  })
}
