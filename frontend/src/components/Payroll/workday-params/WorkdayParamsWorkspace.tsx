import { useQuery } from "@tanstack/react-query"
import { Plus, Search } from "lucide-react"
import { useEffect, useRef, useState } from "react"

import { PayrollWorkdayParamsService, type WorkdayParamPublic } from "@/client"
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
import { workdayParamsQueryKey, workdayRevisionsQueryKey } from "./queries"
import { WorkdayParamCreateForm } from "./WorkdayParamCreateForm"
import { WorkdayParamDetail } from "./WorkdayParamDetail"
import { WorkdayParamEditForm } from "./WorkdayParamEditForm"
import { WorkdayParamTable } from "./WorkdayParamTable"

type StatusFilter = "all" | "active" | "inactive"

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: "all", label: "全部状态" },
  { value: "active", label: "启用" },
  { value: "inactive", label: "停用" },
]

export function WorkdayParamsWorkspace({ companyId }: { companyId: string }) {
  const [keyword, setKeyword] = useState("")
  const [debouncedKeyword, setDebouncedKeyword] = useState("")
  const [status, setStatus] = useState<StatusFilter>("all")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [editParam, setEditParam] = useState<WorkdayParamPublic | null>(null)
  const keepSelectionRef = useRef<string | null>(null)

  useEffect(() => {
    const timer = window.setTimeout(
      () => setDebouncedKeyword(keyword.trim()),
      300,
    )
    return () => window.clearTimeout(timer)
  }, [keyword])

  const paramsQuery = useQuery({
    queryKey: workdayParamsQueryKey(companyId, {
      keyword: debouncedKeyword,
      status,
    }),
    queryFn: async () => {
      const response = await PayrollWorkdayParamsService.readWorkdayParams({
        query: {
          company_id: companyId,
          skip: 0,
          limit: 500,
          keyword: debouncedKeyword || undefined,
          is_active: status === "all" ? undefined : status === "active",
        },
      })
      return response.data
    },
  })

  const params = paramsQuery.data?.data ?? []
  const count = paramsQuery.data?.count ?? 0
  const hasFilters = debouncedKeyword !== "" || status !== "all"

  useEffect(() => {
    setSelectedId(null)
    keepSelectionRef.current = null
  }, [])

  useEffect(() => {
    if (keepSelectionRef.current) {
      if (params.some((item) => item.id === keepSelectionRef.current)) {
        keepSelectionRef.current = null
      }
      return
    }
    if (paramsQuery.isFetching) return
    if (params.length === 0) {
      setSelectedId(null)
      return
    }
    if (!params.some((item) => item.id === selectedId)) {
      setSelectedId(params[0].id)
    }
  }, [params, paramsQuery.isFetching, selectedId])

  const selected = params.find((item) => item.id === selectedId) ?? null

  const revisionsQuery = useQuery({
    queryKey: workdayRevisionsQueryKey(selected?.id ?? "none"),
    queryFn: async () => {
      const response =
        await PayrollWorkdayParamsService.readWorkdayParamRevisions({
          path: { param_id: selected?.id ?? "" },
          query: { skip: 0, limit: 500 },
        })
      return response.data
    },
    enabled: selected !== null,
  })

  const clearFilters = () => {
    setKeyword("")
    setStatus("all")
  }

  return (
    <div className="flex flex-col gap-4" data-testid="workday-params-page">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
        <div className="relative lg:w-72">
          <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            className="pl-9"
            placeholder="搜索工作日参数名称或编码"
            aria-label="搜索工作日参数"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
        </div>
        <Select
          value={status}
          onValueChange={(value) => setStatus(value as StatusFilter)}
        >
          <SelectTrigger className="w-full lg:w-[150px]" aria-label="状态筛选">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {STATUS_OPTIONS.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {!paramsQuery.isLoading && !paramsQuery.isError && (
          <p className="text-sm text-muted-foreground lg:ml-auto">
            共 <span className="font-medium text-foreground">{count}</span>{" "}
            组工作日参数
          </p>
        )}
        <Button className="shrink-0" onClick={() => setCreateOpen(true)}>
          <Plus className="mr-2 size-4" />
          新建工作日参数
        </Button>
      </div>

      {paramsQuery.isLoading ? (
        <LoadingState />
      ) : paramsQuery.isError ? (
        <ErrorState
          message={getErrorMessage(paramsQuery.error)}
          onRetry={() => {
            void paramsQuery.refetch()
          }}
        />
      ) : params.length === 0 ? (
        <EmptyState
          title={hasFilters ? "没有匹配的工作日参数" : "还没有工作日参数"}
          message={
            hasFilters
              ? "尝试调整搜索关键词或状态筛选。"
              : "创建第一组工作日参数后，岗位薪资装配就可以引用计薪天数、工时与加班倍数。"
          }
          action={
            hasFilters ? (
              <Button variant="outline" onClick={clearFilters}>
                清除筛选
              </Button>
            ) : (
              <Button onClick={() => setCreateOpen(true)}>
                <Plus className="mr-2 size-4" />
                新建工作日参数
              </Button>
            )
          }
        />
      ) : (
        <>
          <WorkdayParamTable
            params={params}
            selectedId={selected?.id ?? null}
            onSelect={(param) => setSelectedId(param.id)}
            onEdit={(param) => setEditParam(param)}
          />
          {selected && (
            <WorkdayParamDetail
              param={selected}
              revisions={revisionsQuery.data?.data ?? []}
              onEdit={() => setEditParam(selected)}
            />
          )}
        </>
      )}

      <WorkdayParamCreateForm
        open={createOpen}
        onOpenChange={setCreateOpen}
        companyId={companyId}
        onCreated={(param) => {
          keepSelectionRef.current = param.id
          setSelectedId(param.id)
        }}
      />
      <WorkdayParamEditForm
        open={editParam !== null}
        onOpenChange={(open) => {
          if (!open) setEditParam(null)
        }}
        param={editParam}
        onUpdated={() => setEditParam(null)}
      />
    </div>
  )
}
