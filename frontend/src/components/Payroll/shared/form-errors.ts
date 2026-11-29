import type { FieldValues, Path, UseFormReturn } from "react-hook-form"

import { getFieldErrors } from "@/lib/api-error"

/**
 * Map 409 ``field_errors`` / 422 field pairs onto a form. Returns how many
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
