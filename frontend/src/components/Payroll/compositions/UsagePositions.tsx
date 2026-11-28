import type { CompositionPositionPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { cn } from "@/lib/utils"

interface UsagePositionsProps {
  positions: CompositionPositionPublic[]
  emptyLabel?: string
  compact?: boolean
  className?: string
}

/** Position assemblies that reference this composition identity. */
export function UsagePositions({
  positions,
  emptyLabel = "暂无岗位引用",
  compact = false,
  className,
}: UsagePositionsProps) {
  if (positions.length === 0) {
    return (
      <span className={cn("text-sm text-muted-foreground", className)}>
        {emptyLabel}
      </span>
    )
  }

  return (
    <div className={cn("flex flex-wrap gap-1", className)}>
      {positions.map((position) => (
        <Badge
          key={position.id}
          variant={position.is_active ? "secondary" : "outline"}
          className={compact ? "text-xs" : undefined}
        >
          {position.position_code} {position.position_name}
        </Badge>
      ))}
    </div>
  )
}
