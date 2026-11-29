import { useMemo } from "react"

import type { PayrollFieldMetaPublic } from "@/client"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  SALARY_FIELD_CATEGORY_LABELS,
  type SalaryFieldCategory,
} from "@/lib/payroll-enums"

const CATEGORY_ORDER: SalaryFieldCategory[] = [
  "earning",
  "addon",
  "deduction",
  "total",
  "reference",
]

interface ColumnSettingsDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  fields: PayrollFieldMetaPublic[]
  hidden: Set<string>
  onToggle: (fieldKey: string) => void
  onReset: () => void
}

/**
 * Column settings are a browser-local view preference. They only select among
 * fields the definition marks visible; hidden definitions never appear.
 */
export function ColumnSettingsDialog({
  open,
  onOpenChange,
  fields,
  hidden,
  onToggle,
  onReset,
}: ColumnSettingsDialogProps) {
  const groups = useMemo(() => {
    const visible = fields.filter((field) => field.visible)
    return CATEGORY_ORDER.map((category) => ({
      category,
      fields: visible.filter((field) => field.category === category),
    })).filter((group) => group.fields.length > 0)
  }, [fields])

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-h-[80vh] overflow-y-auto sm:max-w-2xl"
        data-testid="column-settings-dialog"
      >
        <DialogHeader>
          <DialogTitle>列设置</DialogTitle>
          <DialogDescription>
            列顺序与显隐来自全局字段定义；此处只调整本次查看，不写回配置，也不影响导出（导出始终按全局可见字段输出）。
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-5 sm:grid-cols-2">
          {groups.map((group) => (
            <div key={group.category} className="space-y-2">
              <div className="text-sm font-medium">
                {SALARY_FIELD_CATEGORY_LABELS[group.category]}
              </div>
              {group.fields.map((field) => (
                <label
                  key={field.field_key}
                  className="flex items-center gap-2 text-sm"
                  htmlFor={`column-${field.field_key}`}
                >
                  <Checkbox
                    id={`column-${field.field_key}`}
                    checked={!hidden.has(field.field_key)}
                    onCheckedChange={() => onToggle(field.field_key)}
                  />
                  <span>{field.label}</span>
                  <span className="text-xs text-muted-foreground">
                    {field.field_key}
                  </span>
                </label>
              ))}
            </div>
          ))}
        </div>
        <DialogFooter>
          <Button type="button" variant="ghost" size="sm" onClick={onReset}>
            恢复默认列
          </Button>
          <Button type="button" onClick={() => onOpenChange(false)}>
            完成
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
