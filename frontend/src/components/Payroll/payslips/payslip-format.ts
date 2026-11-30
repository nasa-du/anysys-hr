import type {
  PayrollMonthPublic,
  PayrollResultDetailPublic,
  SalaryFieldCategory,
} from "@/client"
import {
  type PayrollMonthStatus,
  SALARY_FIELD_CATEGORY_LABELS,
  SALARY_FIELD_CATEGORY_ORDER,
  type SalaryFieldFormat,
} from "@/lib/payroll-enums"

export type PayslipMode = "official" | "preview"

export const PAYSLIP_MODE_LABELS: Record<PayslipMode, string> = {
  official: "正式工资条",
  preview: "预览工资条",
}

type PayslipGroupCategory = Exclude<SalaryFieldCategory, "total">

const GROUP_ORDER = SALARY_FIELD_CATEGORY_ORDER.filter(
  (category): category is PayslipGroupCategory => category !== "total",
)

// Keep the summary, subtotal, and format rules in sync with
// backend/app/services/payroll/payslips.py when the contract changes.
const SUBTOTAL_FIELD_BY_CATEGORY: Partial<
  Record<PayslipGroupCategory, string>
> = {
  earning: "normal_pay",
  addon: "addon_sum",
  deduction: "deduct_sum",
}

export const PAYSLIP_SUMMARY_FIELDS = [
  ["gross", "应发工资"],
  ["social_this", "本期社保"],
  ["tax", "本期个税"],
  ["net", "实发工资"],
] as const

const DAY_KEYS = new Set([
  "weekday_full",
  "weekend_full",
  "weekday_attended",
  "weekend_attended",
  "paid_leave_days",
])

const HOUR_KEYS = new Set([
  "ot_weekday_hours",
  "ot_weekend_hours",
  "ot_holiday_hours",
])

const MONETARY_CATEGORIES = new Set<SalaryFieldCategory>([
  "earning",
  "addon",
  "deduction",
  "total",
])

/** Mirror the server's derived field format for snapshot payloads. */
export function formatForField(
  fieldKey: string,
  category: SalaryFieldCategory,
): SalaryFieldFormat {
  if (MONETARY_CATEGORIES.has(category)) return "money"
  if (DAY_KEYS.has(fieldKey)) return "days"
  if (HOUR_KEYS.has(fieldKey)) return "hours"
  return "number"
}

export type PayslipFieldInput = {
  fieldKey: string
  label: string
  category: SalaryFieldCategory
  displayOrder: number
  visible: boolean
  value: string
  format: SalaryFieldFormat
}

export type PayslipGroupView = {
  category: PayslipGroupCategory
  label: string
  fields: PayslipFieldInput[]
  subtotalLabel: string | null
  subtotalValue: string | null
}

export type PayslipSummaryCellView = {
  fieldKey: string
  label: string
  value: string
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function text(value: unknown): string {
  return typeof value === "string" ? value : ""
}

function numberValue(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0
}

function isGroupCategory(
  category: SalaryFieldCategory,
): category is PayslipGroupCategory {
  return (GROUP_ORDER as readonly string[]).includes(category)
}

/** Group visible fields by the global category and attach the three subtotals. */
export function buildPayslipGroups(
  fields: PayslipFieldInput[],
  totals: Record<string, string>,
): PayslipGroupView[] {
  const groups: PayslipGroupView[] = []
  for (const category of GROUP_ORDER) {
    const members = fields
      .filter(
        (field) =>
          field.visible &&
          field.category === category &&
          isGroupCategory(field.category),
      )
      .sort(
        (left, right) =>
          left.displayOrder - right.displayOrder ||
          left.fieldKey.localeCompare(right.fieldKey),
      )
    const subtotalKey = SUBTOTAL_FIELD_BY_CATEGORY[category]
    const subtotalLabel = subtotalKey
      ? `${SALARY_FIELD_CATEGORY_LABELS[category]}小计`
      : null
    const subtotalValue = subtotalKey ? (totals[subtotalKey] ?? "0") : null
    if (members.length === 0 && subtotalKey === undefined) continue
    groups.push({
      category,
      label: SALARY_FIELD_CATEGORY_LABELS[category],
      fields: members,
      subtotalLabel,
      subtotalValue,
    })
  }
  return groups
}

export function buildPayslipSummary(
  totals: Record<string, string>,
): PayslipSummaryCellView[] {
  return PAYSLIP_SUMMARY_FIELDS.map(([fieldKey, label]) => ({
    fieldKey,
    label,
    value: totals[fieldKey] ?? "0",
  }))
}

export type PayslipEmployee = {
  employeeId: string
  employeeNo: string
  employeeName: string
  deptName: string
  positionName: string
}

/** Read the employee list frozen in one paid snapshot payload. */
export function snapshotEmployees(payload: unknown): PayslipEmployee[] {
  if (!isRecord(payload) || !Array.isArray(payload.results)) return []
  return payload.results.flatMap((raw) => {
    if (!isRecord(raw)) return []
    const employeeId = text(raw.employee_id)
    if (!employeeId) return []
    return [
      {
        employeeId,
        employeeNo: text(raw.employee_no),
        employeeName: text(raw.employee_name),
        deptName: text(raw.dept_name),
        positionName: text(raw.position_name),
      },
    ]
  })
}

export type PayslipSource = {
  employeeNo: string
  employeeName: string
  deptName: string
  positionName: string
  companyName: string
  fields: PayslipFieldInput[]
  totals: Record<string, string>
}

/** Project one employee entry from a paid snapshot payload. */
export function snapshotSource(
  payload: unknown,
  employeeId: string,
): PayslipSource | null {
  if (!isRecord(payload) || !Array.isArray(payload.results)) return null
  const entry = payload.results.find(
    (raw) => isRecord(raw) && text(raw.employee_id) === employeeId,
  )
  if (!isRecord(entry)) return null

  const fields: PayslipFieldInput[] = []
  if (isRecord(entry.fields)) {
    for (const [fieldKey, raw] of Object.entries(entry.fields)) {
      if (!isRecord(raw)) continue
      const category = text(raw.category) as SalaryFieldCategory
      fields.push({
        fieldKey,
        label: text(raw.label) || fieldKey,
        category,
        displayOrder: numberValue(raw.display_order),
        visible: raw.visible !== false,
        value: text(raw.value) || "0",
        format: formatForField(fieldKey, category),
      })
    }
  }
  const totals: Record<string, string> = {}
  if (isRecord(entry.totals)) {
    for (const [key, raw] of Object.entries(entry.totals)) {
      totals[key] = typeof raw === "string" ? raw : String(raw ?? "0")
    }
  }
  return {
    employeeNo: text(entry.employee_no),
    employeeName: text(entry.employee_name),
    deptName: text(entry.dept_name),
    positionName: text(entry.position_name),
    companyName: text(entry.company_name),
    fields,
    totals,
  }
}

/** Project the preview result detail onto the payslip display contract. */
export function previewSource(
  detail: PayrollResultDetailPublic,
): PayslipSource {
  const fields = detail.fields.map((field) => ({
    fieldKey: field.field_key,
    label: field.label,
    category: field.category,
    displayOrder: field.display_order,
    visible: field.visible,
    value: field.value,
    format: field.format,
  }))
  const totals: Record<string, string> = {}
  for (const field of detail.fields) {
    if (field.category === "total") totals[field.field_key] = field.value
  }
  return {
    employeeNo: detail.employee.employee_no,
    employeeName: detail.employee.employee_name,
    deptName: detail.attribution.dept_name,
    positionName: detail.attribution.position_name,
    companyName: "",
    fields,
    totals,
  }
}

/** Official only when a paid snapshot exists; preview only while previewable. */
export function payslipModeAvailability(
  status: PayrollMonthStatus,
  hasPaidSnapshot: boolean,
) {
  return {
    official: hasPaidSnapshot,
    preview: status === "calculated" || status === "confirmed",
  }
}

/** Resolve an explicit mode against the month state; falls back when needed. */
export function resolvePayslipMode(
  requested: PayslipMode | undefined,
  status: PayrollMonthStatus,
  hasPaidSnapshot: boolean,
): PayslipMode | null {
  const available = payslipModeAvailability(status, hasPaidSnapshot)
  if (requested === "official") {
    return available.official
      ? "official"
      : available.preview
        ? "preview"
        : null
  }
  if (requested === "preview") {
    return available.preview
      ? "preview"
      : available.official
        ? "official"
        : null
  }
  return available.official ? "official" : available.preview ? "preview" : null
}

export type PayslipModeState = {
  effectiveMode: PayslipMode | null
  availability: { official: boolean; preview: boolean }
}

/** Resolve the requested mode and the modes the month currently supports. */
export function payslipModeState(
  month: PayrollMonthPublic | undefined,
  requested: PayslipMode | undefined,
): PayslipModeState {
  if (!month) {
    return {
      effectiveMode: null,
      availability: { official: false, preview: false },
    }
  }
  const hasPaidSnapshot = Boolean(month.has_paid_snapshot)
  return {
    effectiveMode: resolvePayslipMode(requested, month.status, hasPaidSnapshot),
    availability: payslipModeAvailability(month.status, hasPaidSnapshot),
  }
}

export function payslipDownloadName(
  month: string,
  employeeNo: string,
  employeeName: string,
): string {
  const clean = (value: string) =>
    value
      .replace(/[\\/]/g, "-")
      .replace(/\.\./g, "")
      .replace(/\p{Cc}/gu, "")
      .trim()
  return `工资条-${month}-${clean(employeeNo) || "employee"}-${clean(employeeName)}.pdf`
}
