import { useQuery } from "@tanstack/react-query"
import { Link } from "@tanstack/react-router"
import { Search } from "lucide-react"
import { useEffect, useState } from "react"

import {
  PayrollPositionConfigsService,
  type PositionConfigPublic,
} from "@/client"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { getErrorMessage } from "@/lib/api-error"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import { AssemblyDrawer } from "./AssemblyDrawer"
import { DeleteAssemblyDialog } from "./DeleteAssemblyDialog"
import { EmployeePreviewDialog } from "./EmployeePreviewDialog"
import { PositionConfigTable } from "./PositionConfigTable"
import { positionConfigsQueryKey } from "./queries"

type ConfiguredFilter = "all" | "configured" | "unconfigured"
type PositionActiveFilter = "all" | "active" | "inactive"

const CONFIGURED_OPTIONS: Array<{ value: ConfiguredFilter; label: string }> = [
  { value: "all", label: "全部装配状态" },
  { value: "configured", label: "已装配" },
  { value: "unconfigured", label: "未装配" },
]

const POSITION_ACTIVE_OPTIONS: Array<{
  value: PositionActiveFilter
  label: string
}> = [
  { value: "all", label: "全部岗位状态" },
  { value: "active", label: "启用岗位" },
  { value: "inactive", label: "停用岗位" },
]

export function PositionConfigWorkspace({ companyId }: { companyId: string }) {
  const [keyword, setKeyword] = useState("")
  const [debouncedKeyword, setDebouncedKeyword] = useState("")
  const [configured, setConfigured] = useState<ConfiguredFilter>("all")
  const [positionActive, setPositionActive] =
    useState<PositionActiveFilter>("all")
  const [assemblyPosition, setAssemblyPosition] =
    useState<PositionConfigPublic | null>(null)
  const [previewPosition, setPreviewPosition] =
    useState<PositionConfigPublic | null>(null)
  const [deletePosition, setDeletePosition] =
    useState<PositionConfigPublic | null>(null)

  useEffect(() => {
    const timer = window.setTimeout(
      () => setDebouncedKeyword(keyword.trim()),
      300,
    )
    return () => window.clearTimeout(timer)
  }, [keyword])

  const positionsQuery = useQuery({
    queryKey: positionConfigsQueryKey(companyId, {
      keyword: debouncedKeyword,
      configured,
      positionActive,
    }),
    queryFn: async () => {
      const response = await PayrollPositionConfigsService.readPositionConfigs({
        query: {
          company_id: companyId,
          keyword: debouncedKeyword || undefined,
          configured:
            configured === "all" ? undefined : configured === "configured",
          position_is_active:
            positionActive === "all" ? undefined : positionActive === "active",
          skip: 0,
          limit: 500,
        },
      })
      return response.data
    },
  })

  const positions = positionsQuery.data?.data ?? []
  const count = positionsQuery.data?.count ?? 0
  const unconfigured = positions.filter((position) => !position.configured)
  const affectedEmployees = unconfigured.reduce(
    (total, position) => total + position.employee_count,
    0,
  )
  const hasFilters =
    debouncedKeyword !== "" || configured !== "all" || positionActive !== "all"

  const clearFilters = () => {
    setKeyword("")
    setConfigured("all")
    setPositionActive("all")
  }

  return (
    <div className="flex flex-col gap-4" data-testid="position-config-page">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
        <div className="relative lg:w-72">
          <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            className="pl-9"
            placeholder="搜索岗位名称或编码"
            aria-label="搜索岗位"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
        </div>
        <Select
          value={configured}
          onValueChange={(value) => setConfigured(value as ConfiguredFilter)}
        >
          <SelectTrigger
            className="w-full lg:w-[170px]"
            aria-label="装配状态筛选"
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {CONFIGURED_OPTIONS.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select
          value={positionActive}
          onValueChange={(value) =>
            setPositionActive(value as PositionActiveFilter)
          }
        >
          <SelectTrigger
            className="w-full lg:w-[170px]"
            aria-label="岗位状态筛选"
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {POSITION_ACTIVE_OPTIONS.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {!positionsQuery.isLoading && !positionsQuery.isError && (
          <p
            className="text-sm text-muted-foreground lg:ml-auto"
            data-testid="position-config-summary"
          >
            共 <span className="font-medium text-foreground">{count}</span>{" "}
            个岗位 · 未装配{" "}
            <span
              className="font-medium text-amber-700 dark:text-amber-300"
              data-testid="position-unconfigured-count"
            >
              {unconfigured.length}
            </span>{" "}
            个 · 涉及员工{" "}
            <span
              className="font-medium text-amber-700 dark:text-amber-300"
              data-testid="position-affected-employees"
            >
              {affectedEmployees}
            </span>{" "}
            名
          </p>
        )}
      </div>

      {positionsQuery.isLoading ? (
        <LoadingState />
      ) : positionsQuery.isError ? (
        <ErrorState
          message={getErrorMessage(positionsQuery.error)}
          onRetry={() => {
            void positionsQuery.refetch()
          }}
        />
      ) : positions.length === 0 ? (
        <EmptyState
          title={hasFilters ? "没有匹配的岗位" : "还没有岗位"}
          message={
            hasFilters
              ? "尝试调整搜索关键词、装配状态或岗位状态。"
              : "请先在「岗位」页面创建岗位，再为岗位装配薪资构成、计算方案与工作日参数。"
          }
          action={
            hasFilters ? (
              <Button variant="outline" onClick={clearFilters}>
                清除筛选
              </Button>
            ) : (
              <Button asChild variant="outline">
                <Link to="/positions">前往岗位页面</Link>
              </Button>
            )
          }
        />
      ) : (
        <PositionConfigTable
          positions={positions}
          onAssemble={setAssemblyPosition}
          onPreview={setPreviewPosition}
          onDelete={setDeletePosition}
        />
      )}

      <AssemblyDrawer
        open={assemblyPosition !== null}
        onOpenChange={(open) => {
          if (!open) setAssemblyPosition(null)
        }}
        companyId={companyId}
        position={assemblyPosition}
        onSaved={(saved) => {
          setAssemblyPosition((current) =>
            current?.position_id === saved.position_id ? null : current,
          )
          void positionsQuery.refetch()
        }}
      />
      <EmployeePreviewDialog
        open={previewPosition !== null}
        onOpenChange={(open) => {
          if (!open) setPreviewPosition(null)
        }}
        position={previewPosition}
      />
      <DeleteAssemblyDialog
        position={deletePosition}
        onOpenChange={(open) => {
          if (!open) setDeletePosition(null)
        }}
        onDeleted={(deleted) => {
          setDeletePosition(null)
          void positionsQuery.refetch()
          setAssemblyPosition((current) =>
            current?.position_id === deleted.position_id ? null : current,
          )
        }}
      />
    </div>
  )
}
