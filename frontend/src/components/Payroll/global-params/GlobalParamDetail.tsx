import { Database, History, Pencil } from "lucide-react"

import type { ConfigRevisionPublic, GlobalParamPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { RevisionHistory } from "../shared/RevisionHistory"

const BUILT_IN_FUNCTIONS = [
  "ROUND(x, n) 四舍五入",
  "SUM(a, b, …) 求和",
  "MIN / MAX / ABS",
  "IF(条件, 真值, 假值) 惰性",
  "+ - * / ( )",
  "> < >= <= == !=",
]

interface GlobalParamDetailProps {
  param: GlobalParamPublic
  revisions: ConfigRevisionPublic[]
  onEdit: () => void
}

function ValueBlock({ param }: { param: GlobalParamPublic }) {
  if (param.value_type === "number") {
    return (
      <code
        className="text-lg font-semibold tabular-nums"
        data-testid="global-param-value"
      >
        {param.numeric_value ?? "—"}
      </code>
    )
  }

  return (
    <pre
      className="max-h-56 overflow-auto rounded-md bg-muted/40 p-2 text-xs"
      data-testid="global-param-value"
    >
      {JSON.stringify(param.json_value ?? null, null, 2)}
    </pre>
  )
}

/** One system-wide parameter with its value and revision history. */
export function GlobalParamDetail({
  param,
  revisions,
  onEdit,
}: GlobalParamDetailProps) {
  return (
    <div
      className="grid gap-4 lg:grid-cols-2"
      data-testid="global-param-detail"
    >
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2">
            <Database className="size-4" />
            {param.label}
            <Badge variant={param.is_active ? "default" : "secondary"}>
              {param.is_active ? "启用" : "停用"}
            </Badge>
          </CardTitle>
          <CardDescription>
            <code>{param.key}</code> · 分组 {param.category} · 修订 r
            {param.revision_no}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <Badge
              variant={param.value_type === "number" ? "default" : "secondary"}
            >
              {param.value_type === "number" ? "数值参数" : "JSON 参数"}
            </Badge>
            <span className="text-xs text-muted-foreground">
              {param.value_type === "number"
                ? "可在公式中以 {参数键} 引用"
                : "仅作配置参考，公式不可引用"}
            </span>
          </div>

          <ValueBlock param={param} />

          <p className="text-sm">{param.note ?? "暂无说明"}</p>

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
            每次编辑追加完整键值快照，并进入后续核算的配置快照。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <RevisionHistory
            revisions={revisions}
            entityLabel="全局参数"
            testId="global-param-revisions"
            revisionTestId={(versionNo) => `global-revision-${versionNo}`}
            summary={(revision) => {
              const snapshot = revision.snapshot as Record<string, unknown>
              if (snapshot.value_type === "number") {
                return (
                  <span className="text-muted-foreground">
                    数值：{String(snapshot.numeric_value)}
                  </span>
                )
              }
              return (
                <span className="break-all text-muted-foreground">
                  JSON：{JSON.stringify(snapshot.json_value)}
                </span>
              )
            }}
          />
        </CardContent>
      </Card>

      <Card className="lg:col-span-2">
        <CardHeader>
          <CardTitle className="text-base">内置函数</CardTitle>
          <CardDescription>
            公式 V1 白名单；个税与社保本期仍由导入提供，参数只作口径与试算。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap gap-2">
            {BUILT_IN_FUNCTIONS.map((item) => (
              <code
                key={item}
                className="rounded-md border bg-muted/30 px-2 py-1 text-xs"
              >
                {item}
              </code>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
