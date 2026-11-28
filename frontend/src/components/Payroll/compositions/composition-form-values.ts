import type { FieldValues, Path, UseFormReturn } from "react-hook-form"

import { getFieldErrors } from "@/lib/api-error"
import type { CompositionFormValues } from "./composition-form-schema"
import {
  COMPOSITION_AMOUNT_KEYS,
  type CompositionAmountKey,
  centsToInput,
  toCents,
} from "./composition-money"

export const EMPTY_COMPOSITION_FORM_VALUES: CompositionFormValues = {
  comp_code: "",
  comp_name: "",
  note: "",
  change_note: "",
  base_salary: "0.00",
  hightemp_subsidy: "0.00",
  performance_salary: "0.00",
  overtime_pay: "0.00",
  confidentiality_allowance: "0.00",
  social_subsidy: "0.00",
  noncompete_subsidy: "0.00",
}

/** Empty inputs mean zero; the server keeps the two-decimal scale. */
export function normalizeAmount(value: string): string {
  const trimmed = value.trim()
  return trimmed === "" ? "0.00" : trimmed
}

/** Render an API decimal as a two-decimal input value. */
export function amountInputValue(value: string): string {
  const cents = toCents(value)
  return cents === null ? "0.00" : centsToInput(cents)
}

export function amountsPayload(
  data: CompositionFormValues,
): Record<CompositionAmountKey, string> {
  return Object.fromEntries(
    COMPOSITION_AMOUNT_KEYS.map((key) => [key, normalizeAmount(data[key])]),
  ) as Record<CompositionAmountKey, string>
}

/**
 * Map 409 ``field_errors`` / 422 field pairs onto the form. Returns how many
 * errors landed on a real field so callers can fall back to a toast.
 */
export function applyServerFieldErrors<T extends FieldValues>(
  form: UseFormReturn<T>,
  error: unknown,
): number {
  const fieldErrors = getFieldErrors(error)
  let mapped = 0
  for (const [field, message] of Object.entries(fieldErrors)) {
    if (field in form.getValues()) {
      form.setError(field as Path<T>, { message })
      mapped += 1
    }
  }
  return mapped
}
