import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { AxiosError } from "axios"

import {
  type PayrollResultDetailPublic,
  type PayrollResultsPublic,
  PayrollResultsService,
} from "@/client"
import { getErrorDetail } from "@/lib/api-error"
import { downloadBlob } from "@/lib/download"

export type ResultFilters = {
  deptId?: string | null
  positionId?: string | null
  costOrgId?: string | null
  includeDescendants?: boolean
  unassigned?: boolean
  keyword?: string
  sort?: string | null
}

export type ResultListParams = ResultFilters & {
  skip: number
  limit: number
}

export const payrollResultsQueryKey = (
  companyId: string,
  month: string,
  params: ResultListParams,
) =>
  [
    "payroll",
    "results",
    "list",
    companyId,
    month,
    params.deptId ?? "",
    params.positionId ?? "",
    params.costOrgId ?? "",
    params.includeDescendants ?? true,
    params.unassigned ?? false,
    params.keyword ?? "",
    params.sort ?? "",
    params.skip,
    params.limit,
  ] as const

export const payrollResultDetailQueryKey = (
  companyId: string,
  month: string,
  employeeId: string,
) => ["payroll", "results", "detail", companyId, month, employeeId] as const

function commonQuery(companyId: string, month: string, params: ResultFilters) {
  return {
    company_id: companyId,
    month,
    ...(params.deptId ? { dept_id: params.deptId } : {}),
    ...(params.positionId ? { position_id: params.positionId } : {}),
    ...(params.costOrgId ? { cost_org_id: params.costOrgId } : {}),
    include_descendants: params.includeDescendants ?? true,
    unassigned: params.unassigned ?? false,
    ...(params.keyword ? { keyword: params.keyword } : {}),
    ...(params.sort ? { sort: params.sort } : {}),
  }
}

function listQuery(companyId: string, month: string, params: ResultListParams) {
  return {
    ...commonQuery(companyId, month, params),
    skip: params.skip,
    limit: params.limit,
  }
}

export function usePayrollResults(
  companyId: string,
  month: string,
  params: ResultListParams,
) {
  return useQuery({
    queryKey: payrollResultsQueryKey(companyId, month, params),
    queryFn: async (): Promise<PayrollResultsPublic> => {
      const response = await PayrollResultsService.readPayrollResults({
        query: listQuery(companyId, month, params),
      })
      return response.data
    },
    enabled: Boolean(companyId && month),
  })
}

export function usePayrollResultDetail(
  companyId: string,
  month: string,
  employeeId: string | null,
) {
  return useQuery({
    queryKey: payrollResultDetailQueryKey(
      companyId,
      month,
      employeeId ?? "none",
    ),
    queryFn: async (): Promise<PayrollResultDetailPublic> => {
      const response = await PayrollResultsService.readPayrollResultDetail({
        path: { employee_id: employeeId ?? "" },
        query: { company_id: companyId, month },
      })
      return response.data
    },
    enabled: employeeId !== null && Boolean(companyId && month),
  })
}

/** Read the JSON domain error out of a blob-typed export failure response. */
async function blobErrorMessage(error: unknown): Promise<string | null> {
  if (!(error instanceof AxiosError)) return null
  const data = error.response?.data
  if (!(data instanceof Blob)) return null
  try {
    const parsed = JSON.parse(await data.text()) as {
      detail?: { message?: unknown; code?: unknown }
    }
    const detail = parsed.detail
    if (
      detail &&
      typeof detail === "object" &&
      typeof detail.message === "string"
    ) {
      return detail.message
    }
  } catch {
    return null
  }
  return null
}

export function useExportPayrollDetail(companyId: string, month: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (params: ResultFilters) => {
      try {
        const response = await PayrollResultsService.exportPayrollResultsXlsx({
          query: commonQuery(companyId, month, params),
        })
        return response.data
      } catch (error) {
        const message = await blobErrorMessage(error)
        if (message) throw new Error(message)
        const detail = getErrorDetail(error)
        if (detail) throw new Error(detail.message)
        throw error
      }
    },
    onSuccess: (data) => {
      downloadBlob(
        data instanceof Blob ? data : new Blob([data]),
        `工资明细-${month}.xlsx`,
      )
      void queryClient.invalidateQueries({ queryKey: ["payroll", "exports"] })
    },
  })
}
