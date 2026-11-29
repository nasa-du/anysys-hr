import type { FieldDefPublic, PayrollImportPreviewPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { PAYROLL_ATTENDANCE_FIELD_KEYS } from "@/lib/payroll-enums"

const IGNORE = "ignore"

export type MappingSelections = Record<number, string>

function isImportable(field: FieldDefPublic): boolean {
  return (
    field.calc_mode === "import" &&
    field.is_active &&
    !PAYROLL_ATTENDANCE_FIELD_KEYS.includes(
      field.field_key as (typeof PAYROLL_ATTENDANCE_FIELD_KEYS)[number],
    )
  )
}

export function importableFields(fields: FieldDefPublic[]): FieldDefPublic[] {
  return fields.filter(isImportable)
}

export function attendanceFieldDefs(
  fields: FieldDefPublic[],
): FieldDefPublic[] {
  return fields.filter((field) =>
    PAYROLL_ATTENDANCE_FIELD_KEYS.includes(
      field.field_key as (typeof PAYROLL_ATTENDANCE_FIELD_KEYS)[number],
    ),
  )
}

export function nonImportableFieldDefs(
  fields: FieldDefPublic[],
): FieldDefPublic[] {
  return fields.filter(
    (field) => !isImportable(field) && !attendanceFieldDefs([field]).length,
  )
}

/** Invert the stored field-to-column mapping into column-index selections. */
export function selectionsFromPreview(
  preview: PayrollImportPreviewPublic,
  template: Record<string, string> | null,
): MappingSelections {
  const headers = preview.batch.header_columns.map((column) => `${column}`)
  const selections: MappingSelections = {}
  for (const [field, column] of Object.entries(
    preview.batch.column_mapping ?? {},
  )) {
    const index = headers.indexOf(`${column}`)
    if (index >= 0) selections[index] = field
  }
  if (template) {
    for (const [field, column] of Object.entries(template)) {
      const index = headers.indexOf(column)
      if (index >= 0 && !selections[index]) selections[index] = field
    }
  }
  return selections
}

/**
 * Turn column-index selections into the server's field-to-column overrides.
 *
 * A field that the server auto-detected from an alias must be explicitly
 * nulled when its column is ignored or reassigned; otherwise the alias would
 * win again on the next preview and the user's choice would be lost.
 */
export function overridesFromSelections(
  selections: MappingSelections,
  storedMapping: Record<string, unknown>,
  headers: string[],
): Record<string, string | number | null> {
  const indexByColumn = new Map<string, number>()
  headers.forEach((header, index) => {
    if (!indexByColumn.has(header)) indexByColumn.set(header, index)
  })
  const overrides: Record<string, string | number | null> = {}
  for (const [field, column] of Object.entries(storedMapping ?? {})) {
    const index = indexByColumn.get(`${column}`)
    if (index === undefined) continue
    if ((selections[index] ?? IGNORE) !== field) overrides[field] = null
  }
  for (const [index, target] of Object.entries(selections)) {
    if (!target || target === IGNORE) continue
    overrides[target] = Number(index)
  }
  return overrides
}

export function mappingProblems(
  headers: string[],
  selections: MappingSelections,
  fields: FieldDefPublic[],
): string[] {
  const problems: string[] = []
  const targets = headers
    .map((_, index) => selections[index])
    .filter((target) => target && target !== IGNORE)
  if (!targets.includes("employee_no")) {
    problems.push("必须把「工号」列映射到员工标识。")
  }
  const duplicate = targets.filter(
    (target, index) => targets.indexOf(target) !== index,
  )
  if (duplicate.length > 0) {
    problems.push(
      `同一系统字段被映射了多次：${[...new Set(duplicate)].join("、")}`,
    )
  }
  const importable = importableFields(fields).map((field) => field.field_key)
  if (!targets.some((target) => importable.includes(target))) {
    problems.push("至少需要映射一个薪资自有列。")
  }
  return problems
}

interface MappingStepProps {
  preview: PayrollImportPreviewPublic
  fields: FieldDefPublic[]
  selections: MappingSelections
  onChange: (selections: MappingSelections) => void
  problems: string[]
}

export function MappingStep({
  preview,
  fields,
  selections,
  onChange,
  problems,
}: MappingStepProps) {
  const headers = preview.batch.header_columns.map((column) => `${column}`)
  const importables = importableFields(fields)
  const attendance = attendanceFieldDefs(fields)
  const nonImportable = nonImportableFieldDefs(fields)
  const attendanceMapped = headers.some((_, index) =>
    attendance.some((field) => field.field_key === selections[index]),
  )
  return (
    <div className="space-y-4" data-testid="import-mapping-step">
      <p className="text-sm text-muted-foreground">
        文件共 {headers.length} 列。考勤自有列可以映射，但提交时不会生效。
      </p>
      <div className="overflow-x-auto rounded-md border">
        <table className="w-full min-w-[560px] text-sm">
          <thead>
            <tr className="border-b bg-muted/40 text-left">
              <th className="px-3 py-2 font-medium">文件列</th>
              <th className="px-3 py-2 font-medium">映射到</th>
              <th className="px-3 py-2 font-medium">说明</th>
            </tr>
          </thead>
          <tbody>
            {headers.map((header, index) => {
              const target = selections[index] ?? IGNORE
              const field = fields.find((item) => item.field_key === target)
              const isAttendance = attendance.some(
                (item) => item.field_key === target,
              )
              return (
                <tr
                  key={`${header}-${index}`}
                  className="border-b last:border-0"
                >
                  <td className="px-3 py-2 font-medium">{header}</td>
                  <td className="px-3 py-2">
                    <Select
                      value={target}
                      onValueChange={(value) =>
                        onChange({ ...selections, [index]: value })
                      }
                    >
                      <SelectTrigger
                        className="w-[220px]"
                        aria-label={`映射列 ${header}`}
                      >
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value={IGNORE}>忽略此列</SelectItem>
                        <SelectGroup>
                          <SelectLabel>标识</SelectLabel>
                          <SelectItem value="employee_no">工号</SelectItem>
                          <SelectItem value="employee_name">姓名</SelectItem>
                        </SelectGroup>
                        <SelectGroup>
                          <SelectLabel>薪资自有列</SelectLabel>
                          {importables.map((item) => (
                            <SelectItem
                              key={item.field_key}
                              value={item.field_key}
                            >
                              {item.label}
                            </SelectItem>
                          ))}
                        </SelectGroup>
                        {attendance.length > 0 && (
                          <SelectGroup>
                            <SelectLabel>
                              考勤自有列（识别但不生效）
                            </SelectLabel>
                            {attendance.map((item) => (
                              <SelectItem
                                key={item.field_key}
                                value={item.field_key}
                              >
                                {item.label}
                              </SelectItem>
                            ))}
                          </SelectGroup>
                        )}
                        {nonImportable.length > 0 && (
                          <SelectGroup>
                            <SelectLabel>非导入字段（忽略）</SelectLabel>
                            {nonImportable.map((item) => (
                              <SelectItem
                                key={item.field_key}
                                value={item.field_key}
                              >
                                {item.label}
                              </SelectItem>
                            ))}
                          </SelectGroup>
                        )}
                      </SelectContent>
                    </Select>
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {isAttendance
                      ? "考勤自有列：仅识别，值不生效"
                      : target === "employee_no"
                        ? "员工唯一匹配键"
                        : target === "employee_name"
                          ? "仅用于姓名一致性警告"
                          : target === IGNORE
                            ? "忽略"
                            : field?.calc_mode === "import"
                              ? "薪资自有列：参与覆盖式写入"
                              : "非导入字段：忽略"}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {attendanceMapped && (
        <div className="rounded-md border border-amber-500/40 bg-amber-500/5 px-3 py-2 text-sm">
          已映射考勤自有列；这些列不会覆盖考勤来源，只会在预览中标注忽略。
        </div>
      )}
      {problems.map((problem) => (
        <div
          key={problem}
          className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive"
        >
          {problem}
        </div>
      ))}
      <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
        <Badge variant="outline">出现列 × 全范围覆盖</Badge>
        <Badge variant="outline">未出现的列不动</Badge>
        <Badge variant="outline">缺失员工按 0 写入</Badge>
      </div>
    </div>
  )
}
