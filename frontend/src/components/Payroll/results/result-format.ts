import type { SalaryFieldFormat } from "@/lib/payroll-enums"

const FORMATTERS: Record<SalaryFieldFormat, Intl.NumberFormat> = {
  money: new Intl.NumberFormat("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }),
  days: new Intl.NumberFormat("zh-CN", {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  }),
  hours: new Intl.NumberFormat("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }),
  number: new Intl.NumberFormat("zh-CN", {
    minimumFractionDigits: 0,
    maximumFractionDigits: 4,
  }),
}

/** Format a server-presented payroll value for the list and detail drawer. */
export function formatPayrollValue(
  value: string | null | undefined,
  format: SalaryFieldFormat,
): string {
  if (value === null || value === undefined || value === "") return "—"
  const amount = Number(value)
  if (!Number.isFinite(amount)) return value
  return FORMATTERS[format].format(amount)
}
