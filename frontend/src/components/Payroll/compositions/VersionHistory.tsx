import type { CompositionVersionPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { formatDateTimeShanghai } from "@/lib/datetime"
import { formatMoney } from "./composition-money"

interface VersionHistoryProps {
  versions: CompositionVersionPublic[]
  currentVersionId: string
}

/** Immutable amount versions newest first, with the current one highlighted. */
export function VersionHistory({
  versions,
  currentVersionId,
}: VersionHistoryProps) {
  if (versions.length === 0) {
    return <p className="text-sm text-muted-foreground">暂无版本。</p>
  }

  return (
    <div className="space-y-2">
      {versions.map((version) => {
        const isCurrent = version.id === currentVersionId
        return (
          <div
            key={version.id}
            className={`rounded-md border p-3 ${
              isCurrent ? "border-primary/40 bg-primary/5" : ""
            }`}
            data-testid={`composition-version-${version.version_no}`}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold">v{version.version_no}</span>
              <Badge variant={isCurrent ? "default" : "secondary"}>
                {isCurrent ? "当前" : "历史"}
              </Badge>
              <span className="ml-auto text-xs text-muted-foreground">
                {formatDateTimeShanghai(version.created_at)}
                {version.created_by_name ? ` · ${version.created_by_name}` : ""}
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
            <p className="mt-2 text-sm">{version.change_note ?? "无备注"}</p>
          </div>
        )
      })}
    </div>
  )
}
