import {
  type AttendanceImportDataType,
  IMPORT_DATA_TYPE_OPTIONS,
} from "@/lib/enums"

/**
 * Central registry for the ten import templates linked from the help guide.
 * A Markdown link uses `download:<target>`, where `<target>` is the registry key,
 * for example `download:attendance/punch/blank` or `download:payroll/sample`.
 */

export type HelpTemplateVariant = "blank" | "sample"

type HelpTemplateBase = {
  variant: HelpTemplateVariant
  /** Human-readable name for the help page. */
  label: string
  /** File name used when saving the workbook. */
  fileName: string
}

export type HelpTemplate =
  | (HelpTemplateBase & {
      kind: "attendance"
      dataType: AttendanceImportDataType
    })
  | (HelpTemplateBase & {
      kind: "payroll"
    })

const VARIANTS: ReadonlyArray<{
  variant: HelpTemplateVariant
  label: string
  fileName: string
}> = [
  { variant: "blank", label: "空白模板", fileName: "空白" },
  { variant: "sample", label: "示例数据", fileName: "示例数据" },
]

/** Template file names cannot contain the `/` used by some enum labels. */
function safeFileName(label: string): string {
  return label.replace(/\//g, "-")
}

function buildRegistry(): Record<string, HelpTemplate> {
  const templates: Record<string, HelpTemplate> = {}

  for (const { value: dataType, label: name } of IMPORT_DATA_TYPE_OPTIONS) {
    for (const { variant, label, fileName } of VARIANTS) {
      const target = `attendance/${dataType}/${variant}`
      templates[target] = {
        kind: "attendance",
        dataType,
        variant,
        label: `${name}${label}`,
        fileName: `${safeFileName(name)}导入模板-${fileName}.xlsx`,
      }
    }
  }

  for (const { variant, label, fileName } of VARIANTS) {
    const target = `payroll/${variant}`
    templates[target] = {
      kind: "payroll",
      variant,
      label: `薪资月度输入${label}`,
      fileName: `薪资月度输入模板-${fileName}.xlsx`,
    }
  }

  return templates
}

export const HELP_TEMPLATES: Readonly<Record<string, HelpTemplate>> =
  buildRegistry()

/** The blank payroll workbook behind the imports page's 「下载模板」 button. */
export const PAYROLL_BLANK_TEMPLATE: HelpTemplate =
  HELP_TEMPLATES["payroll/blank"]

/** Resolve a `download:` target; `null` means the guide has a broken link. */
export function resolveHelpTemplate(target: string): HelpTemplate | null {
  return HELP_TEMPLATES[target] ?? null
}

/**
 * The template endpoint for a registry entry. Payroll templates are
 * company-scoped, so they cannot be resolved until a company is selected.
 */
export function helpTemplateUrl(
  template: HelpTemplate,
  companyId: string | null,
): string | null {
  if (template.kind === "payroll") {
    if (!companyId) return null
    return `/api/v1/payroll/imports/template?company_id=${encodeURIComponent(
      companyId,
    )}&variant=${template.variant}`
  }

  return `/api/v1/attendance/imports/template?data_type=${template.dataType}&variant=${template.variant}`
}
