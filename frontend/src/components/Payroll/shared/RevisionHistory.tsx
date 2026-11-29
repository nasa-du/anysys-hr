import type { ReactNode } from "react"

import type { ConfigRevisionPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { formatDateTimeShanghai } from "@/lib/datetime"

interface RevisionHistoryProps {
  revisions: ConfigRevisionPublic[]
  entityLabel: string
  testId?: string
  revisionTestId?: (versionNo: number) => string
  summary: (revision: ConfigRevisionPublic) => ReactNode
}

/** Append-only configuration revisions, newest first. */
export function RevisionHistory({
  revisions,
  entityLabel,
  testId,
  revisionTestId,
  summary,
}: RevisionHistoryProps) {
  if (revisions.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">暂无{entityLabel}修订。</p>
    )
  }

  return (
    <div className="space-y-2" data-testid={testId}>
      {revisions.map((revision) => (
        <div
          key={revision.id}
          className="rounded-md border p-3"
          data-testid={revisionTestId?.(revision.version_no)}
        >
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline">r{revision.version_no}</Badge>
            <span className="text-xs text-muted-foreground">
              {formatDateTimeShanghai(revision.changed_at)}
              {revision.changed_by_name ? ` · ${revision.changed_by_name}` : ""}
            </span>
          </div>
          <div className="mt-2 text-sm">{summary(revision)}</div>
          <p className="mt-2 text-sm text-muted-foreground">
            {revision.change_note ?? "无修订说明"}
          </p>
          <details className="mt-2">
            <summary className="cursor-pointer text-xs text-muted-foreground">
              查看快照
            </summary>
            <pre className="mt-2 max-h-60 overflow-auto rounded bg-muted/40 p-2 text-xs">
              {JSON.stringify(revision.snapshot, null, 2)}
            </pre>
          </details>
        </div>
      ))}
    </div>
  )
}
