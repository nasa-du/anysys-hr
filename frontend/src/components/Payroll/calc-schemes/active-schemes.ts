import { useQuery } from "@tanstack/react-query"

import { type CalcSchemePublic, PayrollCalcSchemesService } from "@/client"

export const activeSchemesQueryKey = (companyId: string) =>
  ["payroll", "calc-schemes", "active", companyId] as const

/** Enabled schemes available for a field trial or override selector. */
export function useActiveSchemes(companyId: string) {
  return useQuery({
    queryKey: activeSchemesQueryKey(companyId),
    queryFn: async (): Promise<CalcSchemePublic[]> => {
      const response = await PayrollCalcSchemesService.readCalcSchemes({
        query: {
          company_id: companyId,
          is_active: true,
          skip: 0,
          limit: 500,
        },
      })
      return response.data.data
    },
    enabled: companyId !== "",
  })
}
