import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  PayrollMonthsService,
  PayrollPayslipsService,
  type PayrollResultDetailPublic,
  PayrollResultsService,
} from "@/client"
import { getBlobErrorMessage, getErrorDetail } from "@/lib/api-error"
import { downloadBlob } from "@/lib/download"
import { type PayslipMode, payslipDownloadName } from "./payslip-format"

export const payrollPayslipSnapshotQueryKey = (
  companyId: string,
  snapshotId: string,
) => ["payroll", "payslips", "snapshot", companyId, snapshotId] as const

export const payrollPayslipPreviewListQueryKey = (
  companyId: string,
  month: string,
  keyword: string,
) => ["payroll", "payslips", "preview-list", companyId, month, keyword] as const

export const payrollPayslipPreviewDetailQueryKey = (
  companyId: string,
  month: string,
  employeeId: string,
) => ["payroll", "payslips", "preview", companyId, month, employeeId] as const

/** Paid snapshot with its self-contained payload for the official display. */
export function usePayslipSnapshot(
  companyId: string,
  snapshotId: string | null | undefined,
) {
  return useQuery({
    queryKey: payrollPayslipSnapshotQueryKey(companyId, snapshotId ?? "none"),
    queryFn: async () => {
      const response = await PayrollMonthsService.readPayrollMonthSnapshot({
        path: { snapshot_id: snapshotId ?? "" },
        query: { company_id: companyId, include_payload: true },
      })
      return response.data
    },
    enabled: Boolean(companyId && snapshotId),
  })
}

/** Preview employee picker, read from the current successful run. */
export function usePreviewPayslipEmployees(
  companyId: string,
  month: string,
  keyword: string,
  enabled = true,
) {
  return useQuery({
    queryKey: payrollPayslipPreviewListQueryKey(companyId, month, keyword),
    queryFn: async () => {
      const response = await PayrollResultsService.readPayrollResults({
        query: {
          company_id: companyId,
          month,
          keyword: keyword || undefined,
          skip: 0,
          limit: 50,
        },
      })
      return response.data
    },
    enabled: Boolean(companyId && month && enabled),
  })
}

/** One employee's preview detail; the same row the PDF pins. */
export function usePreviewPayslipDetail(
  companyId: string,
  month: string,
  employeeId: string | null,
) {
  return useQuery({
    queryKey: payrollPayslipPreviewDetailQueryKey(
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
    enabled: Boolean(companyId && month && employeeId),
  })
}

export type DownloadPayslipInput = {
  employeeId: string
  employeeNo: string
  employeeName: string
  calcRunId?: string | null
}

/** Download one payslip and surface the JSON error body from the blob call. */
export function useDownloadPayslip(
  companyId: string,
  month: string,
  mode: PayslipMode,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (input: DownloadPayslipInput) => {
      try {
        const response = await PayrollPayslipsService.readPayslipPdf({
          path: { employee_id: input.employeeId },
          query: {
            company_id: companyId,
            month,
            mode,
            ...(mode === "preview" && input.calcRunId
              ? { calc_run_id: input.calcRunId }
              : {}),
          },
        })
        return response.data
      } catch (error) {
        const message = await getBlobErrorMessage(error)
        if (message) throw new Error(message)
        const detail = getErrorDetail(error)
        if (detail) throw new Error(detail.message)
        throw error
      }
    },
    onSuccess: (data, input) => {
      downloadBlob(
        data instanceof Blob
          ? data
          : new Blob([data], { type: "application/pdf" }),
        payslipDownloadName(month, input.employeeNo, input.employeeName),
      )
      void queryClient.invalidateQueries({ queryKey: ["payroll", "exports"] })
    },
  })
}
