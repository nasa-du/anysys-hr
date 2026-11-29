import { useQuery } from "@tanstack/react-query"
import { Plus, Search } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"

import { type GlobalParamPublic, PayrollGlobalParamsService } from "@/client"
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
import { GlobalParamCreateForm } from "./GlobalParamCreateForm"
import { GlobalParamDetail } from "./GlobalParamDetail"
import { GlobalParamEditForm } from "./GlobalParamEditForm"
import { GlobalParamTable } from "./GlobalParamTable"
import {
  globalCategoriesQueryKey,
  globalParamsQueryKey,
  globalRevisionsQueryKey,
} from "./queries"

type StatusFilter = "all" | "active" | "inactive"
type TypeFilter = "all" | "number" | "json"

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: "all", label: "全部状态" },
  { value: "active", label: "启用" },
  { value: "inactive", label: "停用" },
]

const TYPE_OPTIONS: Array<{ value: TypeFilter; label: string }> = [
  { value: "all", label: "全部类型" },
  { value: "number", label: "数值" },
  { value: "json", label: "JSON" },
]

export function GlobalParamsWorkspace() {
  const [keyword, setKeyword] = useState("")
  const [debouncedKeyword, setDebouncedKeyword] = useState("")
  const [category, setCategory] = useState("all")
  const [valueType, setValueType] = useState<TypeFilter>("all")
  const [status, setStatus] = useState<StatusFilter>("all")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [editParam, setEditParam] = useState<GlobalParamPublic | null>(null)
  const keepSelectionRef = useRef<string | null>(null)

  useEffect(() => {
    const timer = window.setTimeout(
      () => setDebouncedKeyword(keyword.trim()),
      300,
    )
    return () => window.clearTimeout(timer)
  }, [keyword])

  const categoriesQuery = useQuery({
    queryKey: globalCategoriesQueryKey(),
    queryFn: async () => {
      const response = await PayrollGlobalParamsService.readGlobalParams({
        query: { skip: 0, limit: 500 },
      })
      return response.data
    },
  })

  const categories = useMemo(
    () =>
      [
        ...new Set((categoriesQuery.data?.data ?? []).map((p) => p.category)),
      ].sort((a, b) => a.localeCompare(b)),
    [categoriesQuery.data],
  )

  const paramsQuery = useQuery({
    queryKey: globalParamsQueryKey({
      keyword: debouncedKeyword,
      category,
      valueType,
      status,
    }),
    queryFn: async () => {
      const response = await PayrollGlobalParamsService.readGlobalParams({
        query: {
          skip: 0,
          limit: 500,
          keyword: debouncedKeyword || undefined,
          category: category === "all" ? undefined : category,
          value_type:
            valueType === "all" ? undefined : (valueType as "number" | "json"),
          is_active: status === "all" ? undefined : status === "active",
        },
      })
      return response.data
    },
  })

  const params = paramsQuery.data?.data ?? []
  const count = paramsQuery.data?.count ?? 0
  const hasFilters =
    debouncedKeyword !== "" ||
    category !== "all" ||
    valueType !== "all" ||
    status !== "all"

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
    queryKey: globalRevisionsQueryKey(selected?.id ?? "none"),
    queryFn: async () => {
      const response =
        await PayrollGlobalParamsService.readGlobalParamRevisions({
          path: { param_id: selected?.id ?? "" },
          query: { skip: 0, limit: 500 },
        })
      return response.data
    },
    enabled: selected !== null,
  })

  const clearFilters = () => {
    setKeyword("")
    setCategory("all")
    setValueType("all")
    setStatus("all")
  }

  return (
    <div className="flex flex-col gap-4" data-testid="global-params-page">
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative w-full lg:w-64">
          <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            className="pl-9"
            placeholder="搜索参数键或显示名"
            aria-label="搜索全局参数"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
        </div>
        <Select value={category} onValueChange={setCategory}>
          <SelectTrigger className="w-full lg:w-[150px]" aria-label="分组筛选">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部分组</SelectItem>
            {categories.map((item) => (
              <SelectItem key={item} value={item}>
                {item}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select
          value={valueType}
          onValueChange={(value) => setValueType(value as TypeFilter)}
        >
          <SelectTrigger className="w-full lg:w-[130px]" aria-label="类型筛选">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {TYPE_OPTIONS.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select
          value={status}
          onValueChange={(value) => setStatus(value as StatusFilter)}
        >
          <SelectTrigger className="w-full lg:w-[130px]" aria-label="状态筛选">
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
          <p className="text-sm text-muted-foreground">
            共 <span className="font-medium text-foreground">{count}</span>{" "}
            个参数
          </p>
        )}
        <Button
          className="ml-auto shrink-0"
          onClick={() => setCreateOpen(true)}
        >
          <Plus className="mr-2 size-4" />
          新增全局参数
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
          title={hasFilters ? "没有匹配的全局参数" : "还没有全局参数"}
          message={
            hasFilters
              ? "尝试调整搜索关键词或筛选条件。"
              : "新增数值型参数后，它会自动出现在公式编辑器的参数面板中。"
          }
          action={
            hasFilters ? (
              <Button variant="outline" onClick={clearFilters}>
                清除筛选
              </Button>
            ) : (
              <Button onClick={() => setCreateOpen(true)}>
                <Plus className="mr-2 size-4" />
                新增全局参数
              </Button>
            )
          }
        />
      ) : (
        <>
          <GlobalParamTable
            params={params}
            selectedId={selected?.id ?? null}
            onSelect={(param) => setSelectedId(param.id)}
            onEdit={(param) => setEditParam(param)}
          />
          {selected && (
            <GlobalParamDetail
              param={selected}
              revisions={revisionsQuery.data?.data ?? []}
              onEdit={() => setEditParam(selected)}
            />
          )}
        </>
      )}

      <GlobalParamCreateForm
        open={createOpen}
        onOpenChange={setCreateOpen}
        onCreated={(param) => {
          keepSelectionRef.current = param.id
          setSelectedId(param.id)
        }}
      />
      <GlobalParamEditForm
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
