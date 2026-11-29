import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  type PayrollCalcRunPublic,
  type PayrollCalcRunsPublic,
  type PayrollChecklistPublic,
  type PayrollMonthEventsPublic,
  type PayrollMonthPublic,
  type PayrollMonthSnapshotsPublic,
  PayrollMonthsService,
  type RecalcAllPublic,
} from "@/client"

export const payrollMonthQueryKey = (companyId: string, month: string) =>
  ["payroll", "months", "detail", companyId, month] as const

export const payrollChecklistQueryKey = (companyId: string, month: string) =>
  ["payroll", "checklist", companyId, month] as const

export const payrollCalcRunsQueryKey = (companyId: string, month: string) =>
  ["payroll", "calc-runs", companyId, month] as const

export const payrollMonthEventsQueryKey = (companyId: string, month: string) =>
  ["payroll", "events", companyId, month] as const

export const payrollMonthSnapshotsQueryKey = (
  companyId: string,
  month: string,
) => ["payroll", "snapshots", companyId, month] as const

/** Calculation and lifecycle actions affect every downstream payroll view. */
export function invalidateMonthQueries(
  queryClient: ReturnType<typeof useQueryClient>,
): void {
  void queryClient.invalidateQueries({ queryKey: ["payroll", "months"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "checklist"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "calc-runs"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "events"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "snapshots"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "results"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "payslips"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "reports"] })
  void queryClient.invalidateQueries({ queryKey: ["payroll", "cost-stats"] })
}

export function usePayrollMonth(companyId: string, month: string) {
  return useQuery({
    queryKey: payrollMonthQueryKey(companyId, month),
    queryFn: async (): Promise<PayrollMonthPublic> => {
      const response = await PayrollMonthsService.readPayrollMonth({
        path: { month },
        query: { company_id: companyId },
      })
      return response.data
    },
    enabled: Boolean(companyId && month),
  })
}

export function usePayrollChecklist(companyId: string, month: string) {
  return useQuery({
    queryKey: payrollChecklistQueryKey(companyId, month),
    queryFn: async (): Promise<PayrollChecklistPublic> => {
      const response = await PayrollMonthsService.readPayrollMonthChecklist({
        path: { month },
        query: { company_id: companyId },
      })
      return response.data
    },
    enabled: Boolean(companyId && month),
  })
}

export function usePayrollCalcRuns(companyId: string, month: string) {
  return useQuery({
    queryKey: payrollCalcRunsQueryKey(companyId, month),
    queryFn: async (): Promise<PayrollCalcRunsPublic> => {
      const response = await PayrollMonthsService.readPayrollCalcRuns({
        path: { month },
        query: { company_id: companyId, skip: 0, limit: 100 },
      })
      return response.data
    },
    enabled: Boolean(companyId && month),
  })
}

export function usePayrollMonthEvents(companyId: string, month: string) {
  return useQuery({
    queryKey: payrollMonthEventsQueryKey(companyId, month),
    queryFn: async (): Promise<PayrollMonthEventsPublic> => {
      const response = await PayrollMonthsService.readPayrollMonthEvents({
        path: { month },
        query: { company_id: companyId, skip: 0, limit: 100 },
      })
      return response.data
    },
    enabled: Boolean(companyId && month),
  })
}

export function usePayrollMonthSnapshots(companyId: string, month: string) {
  return useQuery({
    queryKey: payrollMonthSnapshotsQueryKey(companyId, month),
    queryFn: async (): Promise<PayrollMonthSnapshotsPublic> => {
      const response = await PayrollMonthsService.readPayrollMonthSnapshots({
        path: { month },
        query: { company_id: companyId, skip: 0, limit: 100 },
      })
      return response.data
    },
    enabled: Boolean(companyId && month),
  })
}

export function useCalculatePayrollMonth(companyId: string, month: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (
      refreshAttendance: boolean,
    ): Promise<PayrollCalcRunPublic> => {
      const response = await PayrollMonthsService.calculatePayrollMonth({
        path: { month },
        query: {
          company_id: companyId,
          refresh_attendance: refreshAttendance,
        },
      })
      return response.data
    },
    onSuccess: () => invalidateMonthQueries(queryClient),
    onError: () => invalidateMonthQueries(queryClient),
  })
}

export function useConfirmPayrollMonth(companyId: string, month: string) {
  return useMonthMutation(() =>
    PayrollMonthsService.confirmPayrollMonth({
      path: { month },
      query: { company_id: companyId },
    }),
  )
}

export function useUnconfirmPayrollMonth(companyId: string, month: string) {
  return useMonthMutation(() =>
    PayrollMonthsService.unconfirmPayrollMonth({
      path: { month },
      query: { company_id: companyId },
    }),
  )
}

export function usePayPayrollMonth(companyId: string, month: string) {
  return useMonthMutation(() =>
    PayrollMonthsService.payPayrollMonth({
      path: { month },
      query: { company_id: companyId },
    }),
  )
}

export function useUnlockPayrollMonth(companyId: string, month: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (reason: string): Promise<PayrollMonthPublic> => {
      const response = await PayrollMonthsService.unlockPayrollMonth({
        path: { month },
        query: { company_id: companyId },
        body: { reason },
      })
      return response.data
    },
    onSuccess: () => invalidateMonthQueries(queryClient),
  })
}

export function useDeletePayrollMonth(companyId: string, month: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<string> => {
      const response = await PayrollMonthsService.deletePayrollMonth({
        path: { month },
        query: { company_id: companyId },
      })
      return response.data.message
    },
    onSuccess: () => invalidateMonthQueries(queryClient),
  })
}

export function useRecalculateAllPayrollMonths(companyId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<RecalcAllPublic> => {
      const response = await PayrollMonthsService.recalculateAllPayrollMonths({
        body: { company_id: companyId },
      })
      return response.data
    },
    onSuccess: () => invalidateMonthQueries(queryClient),
    onError: () => invalidateMonthQueries(queryClient),
  })
}

function useMonthMutation(
  request: () => Promise<{ data: PayrollMonthPublic }>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<PayrollMonthPublic> => {
      const response = await request()
      return response.data
    },
    onSuccess: () => invalidateMonthQueries(queryClient),
  })
}
