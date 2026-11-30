import type { PayslipMode } from "./payslip-format"

export type PayslipSearch = {
  mode?: PayslipMode
}

function isMode(value: unknown): value is PayslipMode {
  return value === "official" || value === "preview"
}

/** Keep only a valid payslip mode in the URL; the month lives in its own key. */
export function validatePayslipSearch(
  search: Record<string, unknown>,
): PayslipSearch {
  return isMode(search.mode) ? { mode: search.mode } : {}
}
