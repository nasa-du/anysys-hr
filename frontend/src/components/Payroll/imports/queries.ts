import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  type Body_payroll_imports_preview_imports,
  type ImportBatchRowsPublic,
  PayrollFieldDefsService,
  type PayrollImportBatchesPublic,
  type PayrollImportBatchPublic,
  type PayrollImportCommitPublic,
  type PayrollImportMappingTemplatePublic,
  type PayrollImportPreviewPublic,
  PayrollImportsService,
  type PayrollInputPublic,
  type PayrollInputsPublic,
  PayrollInputsService,
} from "@/client"
import type { PayrollImportRowStatus } from "@/lib/payroll-enums"

export type ImportColumnMapping = Record<string, string | number | null>

export type PreviewRequest = {
  companyId: string
  month: string
  file: File | null
  text: string | null
  sheetName: string | null
  columnMapping: ImportColumnMapping | null
}

export type ImportBatchFilters = {
  status: "all" | "preview" | "committed" | "superseded" | "discarded"
}

export type ImportRowFilters = {
  status: PayrollImportRowStatus | "all"
  severity: "all" | "error" | "warning"
}

export type InputFilters = {
  deptId: string
  positionId: string
  keyword: string
  skip: number
  limit: number
}

export const importBatchesQueryKey = (
  companyId: string,
  month: string,
  filters: ImportBatchFilters,
) => ["payroll", "imports", "list", companyId, month, filters.status] as const

export const importBatchQueryKey = (batchId: string) =>
  ["payroll", "imports", "detail", batchId] as const

export const importBatchRowsQueryKey = (
  batchId: string,
  filters: ImportRowFilters,
  skip: number,
  limit: number,
) =>
  [
    "payroll",
    "imports",
    "rows",
    batchId,
    filters.status,
    filters.severity,
    skip,
    limit,
  ] as const

export const importMappingTemplateQueryKey = (companyId: string) =>
  ["payroll", "imports", "mapping-template", companyId] as const

export const payrollInputsQueryKey = (
  companyId: string,
  month: string,
  filters: InputFilters,
) =>
  [
    "payroll",
    "inputs",
    "list",
    companyId,
    month,
    filters.deptId,
    filters.positionId,
    filters.keyword,
    filters.skip,
    filters.limit,
  ] as const

export const payrollInputQueryKey = (
  companyId: string,
  month: string,
  employeeId: string,
) => ["payroll", "inputs", "detail", companyId, month, employeeId] as const

export const importableFieldsQueryKey = () =>
  ["payroll", "field-defs", "importable"] as const

/** Imports and manual input change month state and every downstream view. */
export function invalidateInputQueries(
  queryClient: ReturnType<typeof useQueryClient>,
): void {
  void queryClient.invalidateQueries({ queryKey: ["payroll", "imports"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "inputs"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "months"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "results"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "checklist"] })
}

/** Parse an upload or pasted text into a persistent preview batch. */
export function usePreviewImport() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (
      request: PreviewRequest,
    ): Promise<PayrollImportPreviewPublic> => {
      const body: Body_payroll_imports_preview_imports = {
        company_id: request.companyId,
        month: request.month,
      }
      if (request.file) body.file = request.file
      if (request.text !== null) body.text = request.text
      if (request.sheetName) body.sheet_name = request.sheetName
      if (request.columnMapping) {
        body.column_mapping = JSON.stringify(request.columnMapping)
      }
      const response = await PayrollImportsService.previewImports({ body })
      return response.data
    },
    onSuccess: () => invalidateInputQueries(queryClient),
  })
}

export function useImportBatches(
  companyId: string,
  month: string,
  status: ImportBatchFilters["status"],
) {
  return useQuery({
    queryKey: importBatchesQueryKey(companyId, month, { status }),
    queryFn: async (): Promise<PayrollImportBatchesPublic> => {
      const response = await PayrollImportsService.readImportBatches({
        query: {
          company_id: companyId,
          month,
          skip: 0,
          limit: 100,
          ...(status === "all" ? {} : { status }),
        },
      })
      return response.data
    },
    enabled: Boolean(companyId && month),
  })
}

export function useImportBatch(batchId: string | null) {
  return useQuery({
    queryKey: importBatchQueryKey(batchId ?? "none"),
    queryFn: async (): Promise<PayrollImportBatchPublic> => {
      const response = await PayrollImportsService.readImportBatch({
        path: { batch_id: batchId ?? "" },
      })
      return response.data
    },
    enabled: batchId !== null,
  })
}

export function useImportBatchRows(
  batchId: string | null,
  filters: ImportRowFilters,
  skip: number,
  limit: number,
) {
  return useQuery({
    queryKey: importBatchRowsQueryKey(batchId ?? "none", filters, skip, limit),
    queryFn: async (): Promise<ImportBatchRowsPublic> => {
      const response = await PayrollImportsService.readImportBatchRows({
        path: { batch_id: batchId ?? "" },
        query: {
          skip,
          limit,
          ...(filters.status === "all" ? {} : { status: filters.status }),
          ...(filters.severity === "all" ? {} : { severity: filters.severity }),
        },
      })
      return response.data
    },
    enabled: batchId !== null,
  })
}

export function useCommitImport() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (batchId: string): Promise<PayrollImportCommitPublic> => {
      const response = await PayrollImportsService.commitImport({
        path: { batch_id: batchId },
      })
      return response.data
    },
    onSuccess: () => invalidateInputQueries(queryClient),
  })
}

export function useDiscardImport() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (batchId: string): Promise<PayrollImportBatchPublic> => {
      const response = await PayrollImportsService.discardImport({
        path: { batch_id: batchId },
      })
      return response.data
    },
    onSuccess: () => invalidateInputQueries(queryClient),
  })
}

export function useMappingTemplate(companyId: string) {
  return useQuery({
    queryKey: importMappingTemplateQueryKey(companyId),
    queryFn: async (): Promise<PayrollImportMappingTemplatePublic | null> => {
      const response = await PayrollImportsService.readMappingTemplate({
        query: { company_id: companyId },
        throwOnError: false,
      })
      return response.data ?? null
    },
    enabled: Boolean(companyId),
  })
}

/** All field definitions, used to build the mapping target list. */
export function useImportableFieldDefs() {
  return useQuery({
    queryKey: importableFieldsQueryKey(),
    queryFn: async () => {
      const response = await PayrollFieldDefsService.readFieldDefs({
        query: { skip: 0, limit: 500 },
      })
      return response.data.data
    },
    staleTime: 60_000,
  })
}

export function usePayrollInputs(
  companyId: string,
  month: string,
  filters: InputFilters,
  enabled = true,
) {
  return useQuery({
    queryKey: payrollInputsQueryKey(companyId, month, filters),
    queryFn: async (): Promise<PayrollInputsPublic> => {
      const response = await PayrollInputsService.readPayrollInputs({
        path: { month },
        query: {
          company_id: companyId,
          skip: filters.skip,
          limit: filters.limit,
          ...(filters.deptId ? { dept_id: filters.deptId } : {}),
          ...(filters.positionId ? { position_id: filters.positionId } : {}),
          ...(filters.keyword ? { keyword: filters.keyword } : {}),
        },
      })
      return response.data
    },
    enabled: Boolean(companyId && month) && enabled,
  })
}

export function usePayrollInput(
  companyId: string,
  month: string,
  employeeId: string | null,
) {
  return useQuery({
    queryKey: payrollInputQueryKey(companyId, month, employeeId ?? "none"),
    queryFn: async (): Promise<PayrollInputPublic> => {
      const response = await PayrollInputsService.readPayrollInput({
        query: { company_id: companyId },
        path: { month, employee_id: employeeId ?? "" },
      })
      return response.data
    },
    enabled: employeeId !== null,
  })
}

export function useUpdatePayrollInput(
  companyId: string,
  month: string,
  employeeId: string,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (
      values: Array<{ field_key: string; value: string | null }>,
    ): Promise<PayrollInputPublic> => {
      const response = await PayrollInputsService.updatePayrollInput({
        query: { company_id: companyId },
        path: { month, employee_id: employeeId },
        body: { values },
      })
      return response.data
    },
    onSuccess: () => invalidateInputQueries(queryClient),
  })
}
