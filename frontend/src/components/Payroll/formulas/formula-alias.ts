/**
 * Formula editor aliases.
 *
 * The API stores canonical ASCII field keys only (ADR-0007). The editor shows
 * Chinese field labels, inserts them from the palette, and converts them back
 * to keys before validating, trialing, or saving. Composition inputs such as
 * ``base_salary`` are not field definitions and keep their ASCII spelling.
 */

export interface FormulaFieldAlias {
  field_key: string
  label: string
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
}

/** Replace ASCII field keys with their Chinese labels for display. */
export function displayFormula(
  formula: string,
  fields: FormulaFieldAlias[],
): string {
  let text = formula
  const ordered = [...fields].sort(
    (a, b) => b.field_key.length - a.field_key.length,
  )
  for (const field of ordered) {
    text = text.replace(
      new RegExp(`\\b${escapeRegExp(field.field_key)}\\b`, "g"),
      field.label,
    )
  }
  return text
}

/** Replace Chinese field labels with ASCII keys before sending to the API. */
export function asciiFormula(
  formula: string,
  fields: FormulaFieldAlias[],
): string {
  let text = formula
  const ordered = [...fields].sort((a, b) => b.label.length - a.label.length)
  for (const field of ordered) {
    text = text.split(field.label).join(field.field_key)
  }
  return text
}

export interface InsertionResult {
  value: string
  cursor: number
  tokenStart: number
}

/** Insert a token at the cursor, keeping a space between operands. */
export function insertToken(
  value: string,
  token: string,
  start: number,
  end: number,
): InsertionResult {
  const before = value.slice(0, start)
  const after = value.slice(end)
  const needsLeadingSpace = before.length > 0 && !/[\s(,+\-*/<>=]$/.test(before)
  const needsTrailingSpace = after.length > 0 && !/^[\s),+\-*/<>=]/.test(after)
  const leading = needsLeadingSpace ? " " : ""
  const inserted = `${leading}${token}${needsTrailingSpace ? " " : ""}`
  return {
    value: `${before}${inserted}${after}`,
    cursor: start + inserted.length,
    tokenStart: start + leading.length,
  }
}

/** The function snippets inserted from the palette. */
export const FUNCTION_SNIPPETS: Record<string, string> = {
  IF: "IF(, , )",
  ROUND: "ROUND(, 2)",
  SUM: "SUM()",
  MIN: "MIN()",
  MAX: "MAX()",
  ABS: "ABS()",
}

/** Where the cursor should land inside a function snippet. */
export function functionCursorOffset(name: string): number {
  return name.length + 1
}
