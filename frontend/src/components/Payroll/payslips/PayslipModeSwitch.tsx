import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { PAYSLIP_MODE_LABELS, type PayslipMode } from "./payslip-format"

interface PayslipModeSwitchProps {
  mode: PayslipMode
  available: { official: boolean; preview: boolean }
  onChange: (mode: PayslipMode) => void
}

/** The one official/preview switch shared by the list and detail pages. */
export function PayslipModeSwitch({
  mode,
  available,
  onChange,
}: PayslipModeSwitchProps) {
  return (
    <Tabs
      value={mode}
      onValueChange={(value) => onChange(value as PayslipMode)}
    >
      <TabsList>
        <TabsTrigger
          value="official"
          disabled={!available.official}
          data-testid="payslip-mode-official"
        >
          {PAYSLIP_MODE_LABELS.official}
        </TabsTrigger>
        <TabsTrigger
          value="preview"
          disabled={!available.preview}
          data-testid="payslip-mode-preview"
        >
          {PAYSLIP_MODE_LABELS.preview}
        </TabsTrigger>
      </TabsList>
    </Tabs>
  )
}
