import { z } from "zod"

export const WORKDAY_NUMERIC_FIELDS = [
  {
    key: "avg_pay_days",
    label: "月平均计薪天数",
    parameter: "avg_pay_days",
    defaultValue: "21.75",
    min: 0,
    max: 999.99,
    minExclusive: true,
    minMessage: "月平均计薪天数必须大于 0",
  },
  {
    key: "work_hours",
    label: "日工作小时",
    parameter: "work_hours",
    defaultValue: "8.00",
    min: 0,
    max: 99.99,
    minExclusive: true,
    minMessage: "日工作小时必须大于 0",
  },
  {
    key: "ot_mult_weekday",
    label: "工作日加班倍数",
    parameter: "ot_mult_weekday",
    defaultValue: "1.50",
    min: 1,
    max: 99.99,
    minExclusive: false,
    minMessage: "工作日加班倍数不能小于 1",
  },
  {
    key: "ot_mult_weekend",
    label: "周末加班倍数",
    parameter: "ot_mult_weekend",
    defaultValue: "2.00",
    min: 1,
    max: 99.99,
    minExclusive: false,
    minMessage: "周末加班倍数不能小于 1",
  },
  {
    key: "ot_mult_holiday",
    label: "节假日加班倍数",
    parameter: "ot_mult_holiday",
    defaultValue: "3.00",
    min: 1,
    max: 99.99,
    minExclusive: false,
    minMessage: "节假日加班倍数不能小于 1",
  },
  {
    key: "min_wage",
    label: "最低工资",
    parameter: "min_wage",
    defaultValue: "2000.00",
    min: 0,
    max: 999999999999.99,
    minExclusive: false,
    minMessage: "最低工资不能小于 0",
  },
] as const

export type WorkdayNumericKey = (typeof WORKDAY_NUMERIC_FIELDS)[number]["key"]

const DECIMAL_INPUT = /^(0|[1-9][0-9]*)(\.[0-9]{1,2})?$/

function decimalField(
  label: string,
  {
    min,
    max,
    minExclusive,
    minMessage,
  }: {
    min: number
    max: number
    minExclusive: boolean
    minMessage: string
  },
) {
  return z
    .string()
    .trim()
    .min(1, `请输入${label}`)
    .refine(
      (value) => DECIMAL_INPUT.test(value),
      `${label}必须是最多两位小数的数字`,
    )
    .refine(
      (value) =>
        !DECIMAL_INPUT.test(value) ||
        (minExclusive ? Number(value) > min : Number(value) >= min),
      minMessage,
    )
    .refine(
      (value) => !DECIMAL_INPUT.test(value) || Number(value) <= max,
      `${label}不能大于 ${max}`,
    )
}

const numericShape = Object.fromEntries(
  WORKDAY_NUMERIC_FIELDS.map((field) => [
    field.key,
    decimalField(field.label, field),
  ]),
) as Record<WorkdayNumericKey, ReturnType<typeof decimalField>>

const notesShape = {
  min_wage_note: z.string().max(500, "最低工资说明不能超过 500 个字符"),
  note: z.string().max(500, "备注不能超过 500 个字符"),
}

export const workdayCreateSchema = z.object({
  workday_code: z
    .string()
    .trim()
    .min(1, "请输入编码")
    .regex(/^[A-Z0-9_-]{1,32}$/, "只能包含大写字母、数字、下划线或短横线"),
  workday_name: z
    .string()
    .trim()
    .min(1, "请输入名称")
    .max(100, "名称不能超过 100 个字符"),
  ...numericShape,
  ...notesShape,
})

export const workdayEditSchema = z.object({
  workday_name: z
    .string()
    .trim()
    .min(1, "请输入名称")
    .max(100, "名称不能超过 100 个字符"),
  ...numericShape,
  ...notesShape,
  is_active: z.boolean(),
  change_note: z.string().max(500, "修订说明不能超过 500 个字符"),
})

export type WorkdayCreateValues = z.infer<typeof workdayCreateSchema>
export type WorkdayEditValues = z.infer<typeof workdayEditSchema>

export type WorkdayNumericValues = Record<WorkdayNumericKey, string>

/** The six pricing values at their documented create defaults. */
export function workdayNumericDefaults(): WorkdayNumericValues {
  return Object.fromEntries(
    WORKDAY_NUMERIC_FIELDS.map((field) => [field.key, field.defaultValue]),
  ) as WorkdayNumericValues
}

/** Read the six pricing values from an API row without listing them again. */
export function workdayNumericValuesFrom(
  values: WorkdayNumericValues,
): WorkdayNumericValues {
  return Object.fromEntries(
    WORKDAY_NUMERIC_FIELDS.map((field) => [field.key, values[field.key]]),
  ) as WorkdayNumericValues
}

export const EMPTY_WORKDAY_CREATE_VALUES: WorkdayCreateValues = {
  workday_code: "",
  workday_name: "",
  ...workdayNumericDefaults(),
  min_wage_note: "",
  note: "",
}

export function workdayCreateDefaults(): WorkdayCreateValues {
  return { ...EMPTY_WORKDAY_CREATE_VALUES }
}

export function workdayEditEmptyValues(): WorkdayEditValues {
  return {
    workday_name: "",
    ...workdayNumericDefaults(),
    min_wage_note: "",
    note: "",
    is_active: true,
    change_note: "",
  }
}

export function numericPayload(
  values: WorkdayNumericValues,
): WorkdayNumericValues {
  return Object.fromEntries(
    WORKDAY_NUMERIC_FIELDS.map((field) => [
      field.key,
      values[field.key].trim(),
    ]),
  ) as WorkdayNumericValues
}

export function workdayEditValuesFrom(
  param: WorkdayNumericValues & {
    workday_name: string
    min_wage_note?: string | null
    note?: string | null
    is_active: boolean
  },
): WorkdayEditValues {
  return {
    workday_name: param.workday_name,
    ...workdayNumericValuesFrom(param),
    min_wage_note: param.min_wage_note ?? "",
    note: param.note ?? "",
    is_active: param.is_active,
    change_note: "",
  }
}
