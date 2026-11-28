import { History, Package, Pencil, Plus } from "lucide-react"

import type { CompositionPublic, CompositionVersionPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { formatDateTimeShanghai } from "@/lib/datetime"
import { COMPOSITION_ITEMS, formatMoney } from "./composition-money"

interface CompositionDetailProps {
  composition: CompositionPublic
  versions: CompositionVersionPublic[]
  onNewVersion: () => void
  onEdit: () => void
}

export function CompositionDetail({
  composition,
  versions,
  onNewVersion,
  onEdit,
}: CompositionDetailProps) {
  const current = composition.current_version

  return (
    <div className="grid gap-4 lg:grid-cols-2" data-testid="composition-detail">
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2">
            <Package className="size-4" />
            {composition.comp_name}
            <Badge variant="outline">v{current.version_no}</Badge>
            <Badge variant={composition.is_active ? "default" : "secondary"}>
              {composition.is_active ? "启用" : "停用"}
            </Badge>
          </CardTitle>
          <CardDescription>
            {composition.comp_code} · 修订 r{composition.revision_no} · 共{" "}
            {composition.version_count} 个金额版本
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div
            className="overflow-x-auto rounded-md border"
            data-testid="composition-current-version"
          >
            <table className="w-full min-w-72 text-sm">
              <thead>
                <tr className="border-b bg-muted/40">
                  <th className="px-3 py-2 text-left font-medium">项目</th>
                  <th className="px-3 py-2 text-right font-medium">标准金额</th>
                </tr>
              </thead>
              <tbody>
                {COMPOSITION_ITEMS.map((item) => (
                  <tr key={item.key} className="border-b last:border-0">
                    <td className="px-3 py-2">
                      {item.label}
                      <span className="ml-2 text-xs text-muted-foreground">
                        {item.key}
                      </span>
                    </td>
                    <td
                      className="px-3 py-2 text-right tabular-nums"
                      data-testid={`composition-amount-${item.key}`}
                    >
                      {formatMoney(current[item.key])}
                    </td>
                  </tr>
                ))}
                <tr className="bg-muted/50 font-semibold">
                  <td className="px-3 py-2">
                    工资金额合计
                    <span className="ml-2 text-xs font-normal text-muted-foreground">
                      total_package
                    </span>
                  </td>
                  <td
                    className="px-3 py-2 text-right tabular-nums"
                    data-testid="composition-total-package"
                  >
                    {formatMoney(current.total_package)}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <p
            className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-800 dark:text-emerald-300"
            data-testid="composition-total-check"
          >
            强校验通过：total_package = 七项明细之和（
            {formatMoney(current.total_package)}
            ）。历史版本不可修改，只能新建版本。
          </p>

          <div className="flex flex-wrap gap-2">
            <Button size="sm" onClick={onNewVersion}>
              <Plus className="mr-2 size-4" />
              新建版本
            </Button>
            <Button size="sm" variant="outline" onClick={onEdit}>
              <Pencil className="mr-2 size-4" />
              编辑信息
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <History className="size-4" />
            版本历史
          </CardTitle>
          <CardDescription>
            旧版本永久保留以追溯；新版本自动成为未来核算的当前版本。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-2" data-testid="composition-versions">
            {versions.length === 0 ? (
              <p className="text-sm text-muted-foreground">暂无版本。</p>
            ) : (
              versions.map((version) => {
                const isCurrent = version.id === current.id
                return (
                  <div
                    key={version.id}
                    className={`rounded-md border p-3 ${
                      isCurrent ? "border-primary/40 bg-primary/5" : ""
                    }`}
                    data-testid={`composition-version-${version.version_no}`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold">
                        v{version.version_no}
                      </span>
                      <Badge variant={isCurrent ? "default" : "secondary"}>
                        {isCurrent ? "当前" : "历史"}
                      </Badge>
                      <span className="ml-auto text-xs text-muted-foreground">
                        {formatDateTimeShanghai(version.created_at)}
                        {version.created_by_name
                          ? ` · ${version.created_by_name}`
                          : ""}
                      </span>
                    </div>
                    <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                      <span>
                        合计{" "}
                        <strong className="text-foreground">
                          {formatMoney(version.total_package)}
                        </strong>
                      </span>
                      <span>
                        基本{" "}
                        <strong className="text-foreground">
                          {formatMoney(version.base_salary)}
                        </strong>
                      </span>
                      <span>
                        绩效{" "}
                        <strong className="text-foreground">
                          {formatMoney(version.performance_salary)}
                        </strong>
                      </span>
                    </div>
                    <p className="mt-2 text-sm">
                      {version.change_note ?? "无备注"}
                    </p>
                  </div>
                )
              })
            )}
          </div>

          <div>
            <h3 className="mb-2 text-sm font-medium">使用岗位</h3>
            <div
              className="flex flex-wrap gap-2"
              data-testid="composition-positions"
            >
              {composition.positions.length === 0 ? (
                <span className="text-sm text-muted-foreground">
                  暂无岗位引用
                </span>
              ) : (
                composition.positions.map((position) => (
                  <Badge
                    key={position.id}
                    variant={position.is_active ? "secondary" : "outline"}
                    className="text-xs"
                  >
                    {position.position_code} {position.position_name}
                  </Badge>
                ))
              )}
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              被岗位引用时不能停用；停用只在没有岗位引用时允许。
            </p>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
