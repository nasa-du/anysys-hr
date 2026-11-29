import type { QueryClient } from "@tanstack/react-query"

export const fieldDefsQueryKey = (filters: {
  keyword: string
  category: string
  calcMode: string
  status: string
  visibility: string
}) => ["payroll", "field-defs", "list", filters] as const

export const fieldRevisionsQueryKey = (fieldId: string) =>
  ["payroll", "config-revisions", "salary_field_def", fieldId] as const

/**
 * Configuration saves invalidate the configuration views plus every monthly
 * view that exposes staleness, matching the payroll client contract.
 */
export function invalidateFieldQueries(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: ["payroll", "field-defs"] })
  void queryClient.invalidateQueries({
    queryKey: ["payroll", "formula-catalog"],
  })
  void queryClient.invalidateQueries({
    queryKey: ["payroll", "config-revisions"],
  })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "months"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "results"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "checklist"] })
}
