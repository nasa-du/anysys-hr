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
import { COMPOSITION_ITEMS, formatMoney } from "./composition-money"
import { UsagePositions } from "./UsagePositions"
import { VersionHistory } from "./VersionHistory"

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
          <div data-testid="composition-versions">
            <VersionHistory versions={versions} currentVersionId={current.id} />
          </div>

          <div>
            <h3 className="mb-2 text-sm font-medium">使用岗位</h3>
            <div data-testid="composition-positions">
              <UsagePositions positions={composition.positions} />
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
