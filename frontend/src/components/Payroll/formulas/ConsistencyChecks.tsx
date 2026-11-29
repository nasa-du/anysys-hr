import { ShieldCheck } from "lucide-react"

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"

const CHECKS = [
  "正常出勤工资 = ROUND(Σ 计薪项, 2)",
  "加减项小计 = ROUND(Σ 加减项, 2)",
  "应发工资 = ROUND(正常出勤工资 + 加减项小计, 2)",
  "扣减项小计 = ROUND(Σ 代扣项, 2)",
  "实发工资 = ROUND(应发工资 + 扣减项小计, 2)",
]

/** The five hard consistency checks shown beside both formula editors. */
export function ConsistencyChecks({ compact = false }: { compact?: boolean }) {
  return (
    <Card data-testid="consistency-checks">
      <CardHeader className={compact ? "pb-2" : undefined}>
        <CardTitle className="flex items-center gap-2 text-base">
          <ShieldCheck className="size-4" />
          五项一致性检查
        </CardTitle>
        {!compact && (
          <CardDescription>
            核算时逐项精确比较；任一项不符将阻止整个核算运行。
          </CardDescription>
        )}
      </CardHeader>
      <CardContent className="flex flex-wrap gap-2">
        {CHECKS.map((check) => (
          <code
            key={check}
            className="rounded-md border bg-muted/30 px-2 py-1 text-xs"
          >
            {check}
          </code>
        ))}
      </CardContent>
    </Card>
  )
}
