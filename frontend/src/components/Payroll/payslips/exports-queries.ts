import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  type DepartmentSummaryPublic,
  type ExportJobCreate,
  type ExportJobPublic,
  type ExportJobsPublic,
  PayrollExportsService,
  PayrollReportsService,
} from "@/client"
import { getBlobErrorMessage, getRequestErrorMessage } from "@/lib/api-error"
import { downloadBlob } from "@/lib/download"

export const payrollDepartmentSummaryQueryKey = (
  companyId: string,
  month: string,
) => ["payroll", "reports", "department-summary", companyId, month] as const

export const payrollExportJobsQueryKey = (companyId: string, month: string) =>
  ["payroll", "exports", "list", companyId, month] as const

/** Frozen-path department summary for one company-month. */
export function useDepartmentSummary(companyId: string, month: string) {
  return useQuery({
    queryKey: payrollDepartmentSummaryQueryKey(companyId, month),
    queryFn: async (): Promise<DepartmentSummaryPublic> => {
      const response = await PayrollReportsService.readDepartmentSummary({
        query: { company_id: companyId, month },
      })
      return response.data
    },
    enabled: Boolean(companyId && month),
  })
}

/** Export audit list for the month; polls while a batch job is active. */
export function useExportJobs(companyId: string, month: string) {
  return useQuery({
    queryKey: payrollExportJobsQueryKey(companyId, month),
    queryFn: async (): Promise<ExportJobsPublic> => {
      const response = await PayrollExportsService.readPayrollExports({
        query: { company_id: companyId, month, skip: 0, limit: 100 },
      })
      return response.data
    },
    enabled: Boolean(companyId && month),
    refetchInterval: (query) => {
      const data = query.state.data
      if (!data) return false
      return data.data.some(
        (job) => job.status === "queued" || job.status === "running",
      )
        ? 2000
        : false
    },
  })
}

export type BatchExportInput = Pick<
  ExportJobCreate,
  "export_type" | "mode" | "filter" | "employee_ids"
>

/** Create a ZIP or merged-PDF payslip job; duplicates return the same job. */
export function useCreateExportJob(companyId: string, month: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (input: BatchExportInput): Promise<ExportJobPublic> => {
      const response = await PayrollExportsService.createPayrollExport({
        body: {
          company_id: companyId,
          month,
          ...input,
        },
      })
      return response.data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["payroll", "exports"] })
    },
    onError: () => {
      void queryClient.invalidateQueries({ queryKey: ["payroll", "exports"] })
    },
  })
}

export function payrollExportFilename(job: ExportJobPublic): string {
  const extension = job.export_type === "payslip_zip" ? "zip" : "pdf"
  return `工资条-${job.month}.${extension}`
}

/** Download a finished batch artifact and count it on the audit row. */
export function useDownloadExport() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (job: ExportJobPublic): Promise<void> => {
      try {
        const response = await PayrollExportsService.downloadPayrollExport({
          path: { job_id: job.id },
        })
        const data = response.data
        downloadBlob(
          data instanceof Blob
            ? data
            : new Blob([data as BlobPart], {
                type: "application/octet-stream",
              }),
          payrollExportFilename(job),
        )
      } catch (error) {
        const message = await getBlobErrorMessage(error)
        if (message) throw new Error(message)
        throw new Error(getRequestErrorMessage(error))
      }
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["payroll", "exports"] })
    },
  })
}

/** Download the department summary workbook (synchronous export). */
export function useExportDepartmentSummary(companyId: string, month: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<void> => {
      try {
        const response =
          await PayrollReportsService.exportDepartmentSummaryXlsx({
            query: { company_id: companyId, month },
          })
        const data = response.data
        downloadBlob(
          data instanceof Blob
            ? data
            : new Blob([data as BlobPart], {
                type: "application/octet-stream",
              }),
          `部门汇总-${month}.xlsx`,
        )
      } catch (error) {
        const message = await getBlobErrorMessage(error)
        if (message) throw new Error(message)
        throw new Error(getRequestErrorMessage(error))
      }
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["payroll", "exports"] })
    },
  })
}
