import { z } from "zod"

import type { CompositionAmountKey } from "./composition-money"
import {
  AMOUNT_INPUT_PATTERN,
  COMPOSITION_AMOUNT_KEYS,
} from "./composition-money"

export type CompositionFormValues = Record<CompositionAmountKey, string> & {
  comp_code: string
  comp_name: string
  note: string
  change_note: string
}

const amountField = z
  .string()
  .trim()
  .regex(AMOUNT_INPUT_PATTERN, "请输入不超过 2 位小数的金额")
  .or(z.literal(""))

const amountShape = Object.fromEntries(
  COMPOSITION_AMOUNT_KEYS.map((key) => [key, amountField]),
) as Record<CompositionAmountKey, typeof amountField>

/** Identity is required on create and absent from the version form. */
export function compositionFormSchema(requireIdentity: boolean) {
  return z
    .object({
      comp_code: z.string(),
      comp_name: z.string(),
      note: z.string().max(500, "备注不能超过 500 个字符"),
      change_note: z.string().max(500, "备注不能超过 500 个字符"),
      ...amountShape,
    })
    .superRefine((data, ctx) => {
      if (!requireIdentity) return
      if (data.comp_code.trim() === "") {
        ctx.addIssue({
          code: "custom",
          path: ["comp_code"],
          message: "请输入薪资构成编码",
        })
      } else if (!/^[A-Z0-9_-]{1,32}$/.test(data.comp_code)) {
        ctx.addIssue({
          code: "custom",
          path: ["comp_code"],
          message: "只能包含大写字母、数字、下划线或短横线",
        })
      }
      if (data.comp_name.trim() === "") {
        ctx.addIssue({
          code: "custom",
          path: ["comp_name"],
          message: "请输入薪资构成名称",
        })
      }
    })
}
