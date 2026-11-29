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

export const COLUMN_STORAGE_KEY = "payroll.results.hidden_columns"

/** Hidden column keys are a browser-local convenience, never a server setting. */
export function readHiddenColumns(): Set<string> {
  try {
    const raw = localStorage.getItem(COLUMN_STORAGE_KEY)
    if (!raw) return new Set()
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed)) return new Set()
    return new Set(
      parsed.filter((item): item is string => typeof item === "string"),
    )
  } catch {
    return new Set()
  }
}

export function writeHiddenColumns(hidden: Set<string>): void {
  try {
    localStorage.setItem(COLUMN_STORAGE_KEY, JSON.stringify([...hidden]))
  } catch {
    // Column settings remain usable for this page view without storage.
  }
}
