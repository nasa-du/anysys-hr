/** Composition amount labels, cent-exact math, and display formatting. */

export const COMPOSITION_ITEMS = [
  { key: "base_salary", label: "基本工资" },
  { key: "hightemp_subsidy", label: "高温补贴" },
  { key: "performance_salary", label: "绩效工资" },
  { key: "overtime_pay", label: "加班费标准" },
  { key: "confidentiality_allowance", label: "保密津贴" },
  { key: "social_subsidy", label: "社保补贴" },
  { key: "noncompete_subsidy", label: "竞业补贴" },
] as const

export type CompositionAmountKey = (typeof COMPOSITION_ITEMS)[number]["key"]

export const COMPOSITION_AMOUNT_KEYS: CompositionAmountKey[] =
  COMPOSITION_ITEMS.map((item) => item.key)

/** The labels are also the UI aliases for these composition inputs. */
export const COMPOSITION_AMOUNT_LABELS: Record<CompositionAmountKey, string> =
  Object.fromEntries(
    COMPOSITION_ITEMS.map((item) => [item.key, item.label]),
  ) as Record<CompositionAmountKey, string>

const moneyFormatter = new Intl.NumberFormat("zh-CN", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})

/** Format a decimal string or number with thousands separators and 2 decimals. */
export function formatMoney(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "0.00"
  const amount = typeof value === "string" ? Number(value) : value
  if (!Number.isFinite(amount)) return "0.00"
  return moneyFormatter.format(amount)
}

/** Parse a user-entered amount into integer cents; empty means zero. */
export function toCents(value: string | null | undefined): number | null {
  const text = (value ?? "").trim()
  if (text === "") return 0
  if (!/^\d{1,12}(\.\d{1,2})?$/.test(text)) return null
  const [whole, fraction = ""] = text.split(".")
  return Number(whole) * 100 + Number(fraction.padEnd(2, "0"))
}

export function centsToInput(cents: number): string {
  return (cents / 100).toFixed(2)
}

export function formatCents(cents: number): string {
  return moneyFormatter.format(cents / 100)
}

export function sumCents(
  amounts: Partial<Record<CompositionAmountKey, string>>,
): number {
  return COMPOSITION_AMOUNT_KEYS.reduce(
    (total, key) => total + (toCents(amounts[key]) ?? 0),
    0,
  )
}

/** Every monetary field must be exactly representable at two decimals. */
export const AMOUNT_INPUT_PATTERN = /^\d{1,12}(\.\d{1,2})?$/
