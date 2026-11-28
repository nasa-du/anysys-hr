import { useEffect, useState } from "react"
import { useFormContext, useWatch } from "react-hook-form"
import { StatusSwitch } from "@/components/BasicManagement/shared/StatusSwitch"
import {
  FormControl,
  FormDescription,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form"
import { Input } from "@/components/ui/input"
import type { CompositionFormValues } from "./composition-form-schema"
import {
  COMPOSITION_ITEMS,
  centsToInput,
  formatCents,
  sumCents,
  toCents,
} from "./composition-money"

interface CompositionAmountFieldsProps {
  /**
   * The performance amount may also be entered as the target total minus the
   * other six items; the live total remains the strong check either way.
   */
  allowDerivedPerformance?: boolean
}

export function CompositionAmountFields({
  allowDerivedPerformance = true,
}: CompositionAmountFieldsProps) {
  const form = useFormContext<CompositionFormValues>()
  const values = useWatch({ control: form.control }) as CompositionFormValues
  const [derivePerformance, setDerivePerformance] = useState(false)
  const [targetTotal, setTargetTotal] = useState("")

  const totalCents = sumCents(values)
  const otherCents = COMPOSITION_ITEMS.filter(
    (item) => item.key !== "performance_salary",
  ).reduce((total, item) => total + (toCents(values[item.key]) ?? 0), 0)
  const targetCents = toCents(targetTotal)
  const deriveError =
    derivePerformance && targetCents !== null && targetCents < otherCents
      ? "合计不能小于其余六项之和"
      : null

  useEffect(() => {
    if (
      !derivePerformance ||
      targetCents === null ||
      targetCents < otherCents
    ) {
      return
    }
    const derived = centsToInput(targetCents - otherCents)
    if (form.getValues("performance_salary") !== derived) {
      form.setValue("performance_salary", derived, {
        shouldValidate: true,
        shouldDirty: true,
      })
    }
  }, [derivePerformance, form, otherCents, targetCents])

  return (
    <div className="space-y-4">
      {allowDerivedPerformance && (
        <div className="flex flex-col gap-3 rounded-md border bg-muted/30 p-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="text-sm font-medium">按合计倒算绩效</p>
            <p className="text-xs text-muted-foreground">
              绩效 = 目标合计 − 其余六项；保存时仍以七项之和为准。
            </p>
          </div>
          <div className="flex items-center gap-3">
            <StatusSwitch
              checked={derivePerformance}
              aria-label="按合计倒算绩效"
              onCheckedChange={(checked) => {
                setDerivePerformance(checked)
                if (checked) setTargetTotal(centsToInput(totalCents))
              }}
            />
            {derivePerformance && (
              <Input
                className="w-36"
                inputMode="decimal"
                aria-label="目标合计"
                value={targetTotal}
                onChange={(event) => setTargetTotal(event.target.value)}
              />
            )}
          </div>
        </div>
      )}
      {deriveError && (
        <p className="text-sm text-destructive" role="alert">
          {deriveError}
        </p>
      )}

      <div className="grid gap-4 sm:grid-cols-2">
        {COMPOSITION_ITEMS.map((item) => {
          const derivedPerformance =
            derivePerformance && item.key === "performance_salary"
          return (
            <FormField
              key={item.key}
              control={form.control}
              name={item.key}
              render={({ field }) => (
                <FormItem>
                  <FormLabel>{item.label}</FormLabel>
                  <FormControl>
                    <Input
                      inputMode="decimal"
                      placeholder="0.00"
                      aria-label={item.label}
                      data-testid={`composition-amount-input-${item.key}`}
                      disabled={derivedPerformance}
                      {...field}
                    />
                  </FormControl>
                  <FormDescription className="text-xs">
                    {item.key}
                  </FormDescription>
                  <FormMessage />
                </FormItem>
              )}
            />
          )
        })}
      </div>

      <div
        className="flex items-center justify-between rounded-md border border-primary/30 bg-primary/5 px-4 py-3"
        data-testid="composition-live-total"
      >
        <div>
          <p className="text-sm font-medium">工资金额合计</p>
          <p className="text-xs text-muted-foreground">
            total_package · 实时汇总
          </p>
        </div>
        <span className="text-lg font-semibold tabular-nums" aria-live="polite">
          {formatCents(totalCents)}
        </span>
      </div>
    </div>
  )
}
