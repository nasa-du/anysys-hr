import { useFormContext } from "react-hook-form"

import {
  FormControl,
  FormDescription,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form"
import { Input } from "@/components/ui/input"
import {
  WORKDAY_NUMERIC_FIELDS,
  type WorkdayNumericValues,
} from "./workday-form"

/** The six pricing values shared by the create and edit drawers. */
export function WorkdayNumericFields() {
  const { control } = useFormContext<WorkdayNumericValues>()

  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {WORKDAY_NUMERIC_FIELDS.map((field) => (
        <FormField
          key={field.key}
          control={control}
          name={field.key}
          render={({ field: formField }) => (
            <FormItem>
              <FormLabel>
                {field.label} <span className="text-destructive">*</span>
              </FormLabel>
              <FormControl>
                <Input
                  inputMode="decimal"
                  autoComplete="off"
                  data-testid={`workday-field-${field.key}`}
                  {...formField}
                />
              </FormControl>
              <FormDescription>
                公式参数 <code>{`{${field.parameter}}`}</code>
              </FormDescription>
              <FormMessage />
            </FormItem>
          )}
        />
      ))}
    </div>
  )
}
