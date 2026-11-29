import { z } from "zod"

export const GLOBAL_PARAM_KEY_PATTERN = /^[a-z][a-z0-9_]{0,63}$/

// At most 12 integer digits and six decimals, matching NUMERIC(18, 6).
const DECIMAL_INPUT = /^-?(0|[1-9][0-9]{0,11})(\.[0-9]{1,6})?$/

export type JsonParseResult = { ok: true; value: unknown } | { ok: false }

/** Distinguish invalid JSON from the valid JSON literal ``null``. */
export function parseJsonInput(text: string): JsonParseResult {
  try {
    return { ok: true, value: JSON.parse(text) }
  } catch {
    return { ok: false }
  }
}

/** The parsed value after the resolver has accepted the editor text. */
export function jsonValueFromInput(text: string): unknown {
  const result = parseJsonInput(text)
  return result.ok ? result.value : null
}

const valueFields = {
  number_value: z.string(),
  json_text: z.string(),
}

function checkValueShape(
  data: {
    value_type: "number" | "json"
    number_value: string
    json_text: string
  },
  ctx: z.RefinementCtx,
) {
  if (data.value_type === "number") {
    const text = data.number_value.trim()
    if (text === "") {
      ctx.addIssue({
        code: "custom",
        path: ["number_value"],
        message: "请输入数值",
      })
      return
    }
    if (!DECIMAL_INPUT.test(text)) {
      ctx.addIssue({
        code: "custom",
        path: ["number_value"],
        message: "请输入最多六位小数、最多 12 位整数的数字",
      })
    }
    return
  }

  const text = data.json_text.trim()
  if (text === "") {
    ctx.addIssue({
      code: "custom",
      path: ["json_text"],
      message: "请输入 JSON 值",
    })
    return
  }
  const result = parseJsonInput(text)
  if (!result.ok) {
    ctx.addIssue({
      code: "custom",
      path: ["json_text"],
      message: "JSON 格式无效",
    })
    return
  }
  if (result.value === null) {
    ctx.addIssue({
      code: "custom",
      path: ["json_text"],
      message: "JSON 参数不能为空",
    })
  }
}

export const globalCreateSchema = z
  .object({
    key: z
      .string()
      .trim()
      .min(1, "请输入参数键")
      .regex(
        GLOBAL_PARAM_KEY_PATTERN,
        "参数键须为小写字母开头的 snake_case，最长 64 位",
      ),
    label: z
      .string()
      .trim()
      .min(1, "请输入显示名")
      .max(100, "显示名不能超过 100 个字符"),
    category: z
      .string()
      .trim()
      .min(1, "请输入分组")
      .max(32, "分组不能超过 32 个字符"),
    value_type: z.enum(["number", "json"]),
    ...valueFields,
    note: z.string().max(500, "备注不能超过 500 个字符"),
  })
  .superRefine(checkValueShape)

export const globalEditSchema = z
  .object({
    label: z
      .string()
      .trim()
      .min(1, "请输入显示名")
      .max(100, "显示名不能超过 100 个字符"),
    category: z
      .string()
      .trim()
      .min(1, "请输入分组")
      .max(32, "分组不能超过 32 个字符"),
    value_type: z.enum(["number", "json"]),
    ...valueFields,
    note: z.string().max(500, "备注不能超过 500 个字符"),
    is_active: z.boolean(),
    change_note: z.string().max(500, "修订说明不能超过 500 个字符"),
  })
  .superRefine(checkValueShape)

export type GlobalCreateValues = z.infer<typeof globalCreateSchema>
export type GlobalEditValues = z.infer<typeof globalEditSchema>

export const EMPTY_GLOBAL_CREATE_VALUES: GlobalCreateValues = {
  key: "",
  label: "",
  category: "",
  value_type: "number",
  number_value: "",
  json_text: "",
  note: "",
}

export function globalCreateDefaults(): GlobalCreateValues {
  return { ...EMPTY_GLOBAL_CREATE_VALUES }
}

export function globalEditValuesFrom(param: {
  label: string
  category: string
  value_type: "number" | "json"
  numeric_value?: string | null
  json_value?: unknown
  note?: string | null
  is_active: boolean
}): GlobalEditValues {
  return {
    label: param.label,
    category: param.category,
    value_type: param.value_type,
    number_value: param.numeric_value ?? "",
    json_text:
      param.value_type === "json"
        ? JSON.stringify(param.json_value ?? null, null, 2)
        : "",
    note: param.note ?? "",
    is_active: param.is_active,
    change_note: "",
  }
}
