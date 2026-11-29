/** Decimal display helpers shared by payroll configuration pages. */

const moneyFormatter = new Intl.NumberFormat("zh-CN", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})

const decimalFormatter = new Intl.NumberFormat("zh-CN", {
  minimumFractionDigits: 0,
  maximumFractionDigits: 2,
})

/** Format a decimal string or number with thousands separators and 2 decimals. */
export function formatMoney(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "0.00"
  const amount = typeof value === "string" ? Number(value) : value
  if (!Number.isFinite(amount)) return "0.00"
  return moneyFormatter.format(amount)
}

/** Format a count or multiplier with at most two decimals. */
export function formatDecimal(
  value: string | number | null | undefined,
): string {
  if (value === null || value === undefined || value === "") return "0"
  const amount = typeof value === "string" ? Number(value) : value
  if (!Number.isFinite(amount)) return "0"
  return decimalFormatter.format(amount)
}
