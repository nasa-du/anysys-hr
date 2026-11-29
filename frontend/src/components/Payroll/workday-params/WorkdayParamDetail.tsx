import { History, Pencil, Timer } from "lucide-react"

import type { ConfigRevisionPublic, WorkdayParamPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { UsagePositions } from "../compositions/UsagePositions"
import { formatDecimal, formatMoney } from "../shared/number-format"
import { RevisionHistory } from "../shared/RevisionHistory"
import { WORKDAY_NUMERIC_FIELDS } from "./workday-form"

interface WorkdayParamDetailProps {
  param: WorkdayParamPublic
  revisions: ConfigRevisionPublic[]
  onEdit: () => void
}

/** One workday parameter set: values, usage positions, and revisions. */
export function WorkdayParamDetail({
  param,
  revisions,
  onEdit,
}: WorkdayParamDetailProps) {
  return (
    <div
      className="grid gap-4 lg:grid-cols-2"
      data-testid="workday-param-detail"
    >
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2">
            <Timer className="size-4" />
            {param.workday_name}
            <Badge variant={param.is_active ? "default" : "secondary"}>
              {param.is_active ? "启用" : "停用"}
            </Badge>
          </CardTitle>
          <CardDescription>
            {param.workday_code} · 修订 r{param.revision_no} ·{" "}
            {param.position_count} 个岗位引用
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            {WORKDAY_NUMERIC_FIELDS.map((field) => (
              <div key={field.key} className="rounded-md border px-3 py-2">
                <p className="text-xs text-muted-foreground">{field.label}</p>
                <p
                  className="font-medium tabular-nums"
                  data-testid={`workday-value-${field.key}`}
                >
                  {field.key === "min_wage"
                    ? formatMoney(param[field.key])
                    : formatDecimal(param[field.key])}
                </p>
                <p className="mt-0.5 text-[11px] text-muted-foreground">
                  {`{${field.parameter}}`}
                </p>
              </div>
            ))}
          </div>

          {param.min_wage_note && (
            <p className="rounded-md border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
              最低工资说明：{param.min_wage_note}（仅供参考，不参与自动解析）
            </p>
          )}

          <p className="text-sm">{param.note ?? "无备注"}</p>

          <div>
            <h3 className="mb-2 text-sm font-medium">引用岗位</h3>
            <div data-testid="workday-positions">
              <UsagePositions positions={param.positions} />
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              被岗位引用时不能停用；修改只影响后续核算，历史月沿用快照。
            </p>
          </div>

          <Button size="sm" onClick={onEdit}>
            <Pencil className="mr-2 size-4" />
            编辑参数
          </Button>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <History className="size-4" />
            修订记录
          </CardTitle>
          <CardDescription>
            每次编辑追加完整快照；相邻修订即修改前后对比。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <RevisionHistory
            revisions={revisions}
            entityLabel="工作日参数"
            testId="workday-revisions"
            revisionTestId={(versionNo) => `workday-revision-${versionNo}`}
            summary={(revision) => {
              const snapshot = revision.snapshot as Record<string, unknown>
              return (
                <span className="text-muted-foreground">
                  计薪 {String(snapshot.avg_pay_days)} 天 · 工时{" "}
                  {String(snapshot.work_hours)} h · 倍数{" "}
                  {String(snapshot.ot_mult_weekday)} /{" "}
                  {String(snapshot.ot_mult_weekend)} /{" "}
                  {String(snapshot.ot_mult_holiday)} · 最低工资{" "}
                  {formatMoney(String(snapshot.min_wage))}
                </span>
              )
            }}
          />
        </CardContent>
      </Card>
    </div>
  )
}
