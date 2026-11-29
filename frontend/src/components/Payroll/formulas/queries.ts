import { useQuery } from "@tanstack/react-query"

import { type FormulaCatalogPublic, PayrollFormulasService } from "@/client"

export const formulaCatalogQueryKey = (companyId: string) =>
  ["payroll", "formula-catalog", companyId] as const

/** The engine vocabulary and field metadata used by both formula editors. */
export function useFormulaCatalog(companyId: string | null) {
  return useQuery({
    queryKey: formulaCatalogQueryKey(companyId ?? "none"),
    queryFn: async (): Promise<FormulaCatalogPublic> => {
      const response = await PayrollFormulasService.readFormulaCatalog({
        query: { company_id: companyId ?? "" },
      })
      return response.data
    },
    enabled: companyId !== null,
  })
}
