import { PAYSLIP_MODE_LABELS, type PayslipMode } from "./payslip-format"

interface PayslipModeFallbackProps {
  requested: PayslipMode | undefined
  mode: PayslipMode
}

/** Explains an automatic switch when the requested mode is unavailable. */
export function PayslipModeFallback({
  requested,
  mode,
}: PayslipModeFallbackProps) {
  if (requested === undefined || requested === mode) {
    return null
  }
  return (
    <div
      className="rounded-md border bg-muted/40 px-3 py-2 text-sm text-muted-foreground"
      data-testid="payslip-mode-fallback"
    >
      当前月份状态不支持所选口径，已切换为{PAYSLIP_MODE_LABELS[mode]}。
    </div>
  )
}
