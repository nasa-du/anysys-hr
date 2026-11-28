import { useQuery } from "@tanstack/react-query"
import { Plus, Search } from "lucide-react"
import { useEffect, useState } from "react"

import { type CompositionPublic, PayrollCompositionsService } from "@/client"
import {
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/Payroll/shared/StateViews"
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
import { CompositionCreateForm } from "./CompositionCreateForm"
import { CompositionDetail } from "./CompositionDetail"
import { CompositionMetaForm } from "./CompositionMetaForm"
import { CompositionTable } from "./CompositionTable"
import { CompositionVersionForm } from "./CompositionVersionForm"
import { compositionsQueryKey, compositionVersionsQueryKey } from "./queries"

type StatusFilter = "all" | "active" | "inactive"

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: "all", label: "全部状态" },
  { value: "active", label: "启用" },
  { value: "inactive", label: "停用" },
]

export function CompositionWorkspace({ companyId }: { companyId: string }) {
  const [keyword, setKeyword] = useState("")
  const [debouncedKeyword, setDebouncedKeyword] = useState("")
  const [status, setStatus] = useState<StatusFilter>("all")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [versionComposition, setVersionComposition] =
    useState<CompositionPublic | null>(null)
  const [metaComposition, setMetaComposition] =
    useState<CompositionPublic | null>(null)

  useEffect(() => {
    const timer = window.setTimeout(
      () => setDebouncedKeyword(keyword.trim()),
      300,
    )
    return () => window.clearTimeout(timer)
  }, [keyword])

  const compositionsQuery = useQuery({
    queryKey: compositionsQueryKey(companyId, {
      keyword: debouncedKeyword,
      status,
    }),
    queryFn: async () => {
      const response = await PayrollCompositionsService.readCompositions({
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

  const compositions = compositionsQuery.data?.data ?? []
  const count = compositionsQuery.data?.count ?? 0
  const hasFilters = debouncedKeyword !== "" || status !== "all"

  useEffect(() => {
    if (compositions.length === 0) {
      setSelectedId(null)
      return
    }
    if (!compositions.some((item) => item.id === selectedId)) {
      setSelectedId(compositions[0].id)
    }
  }, [compositions, selectedId])

  const selected =
    compositions.find((composition) => composition.id === selectedId) ?? null

  const versionsQuery = useQuery({
    queryKey: compositionVersionsQueryKey(companyId, selected?.id ?? "none"),
    queryFn: async () => {
      const response = await PayrollCompositionsService.readCompositionVersions(
        {
          path: { comp_id: selected?.id ?? "" },
          query: { skip: 0, limit: 500 },
        },
      )
      return response.data
    },
    enabled: selected !== null,
  })

  const clearFilters = () => {
    setKeyword("")
    setStatus("all")
  }

  return (
    <div className="flex flex-col gap-4" data-testid="compositions-page">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
        <div className="relative lg:w-72">
          <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            className="pl-9"
            placeholder="搜索薪资构成名称或编码"
            aria-label="搜索薪资构成"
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
        {!compositionsQuery.isLoading && !compositionsQuery.isError && (
          <p className="text-sm text-muted-foreground lg:ml-auto">
            共 <span className="font-medium text-foreground">{count}</span>{" "}
            个薪资构成
          </p>
        )}
        <Button className="shrink-0" onClick={() => setCreateOpen(true)}>
          <Plus className="mr-2 size-4" />
          新建薪资构成
        </Button>
      </div>

      {compositionsQuery.isLoading ? (
        <LoadingState />
      ) : compositionsQuery.isError ? (
        <ErrorState
          message={getErrorMessage(compositionsQuery.error)}
          onRetry={() => {
            void compositionsQuery.refetch()
          }}
        />
      ) : compositions.length === 0 ? (
        <EmptyState
          title={hasFilters ? "没有匹配的薪资构成" : "还没有薪资构成"}
          message={
            hasFilters
              ? "尝试调整搜索关键词或状态筛选。"
              : "创建第一套薪资构成后，岗位薪资装配就可以复用它的稳定身份。"
          }
          action={
            hasFilters ? (
              <Button variant="outline" onClick={clearFilters}>
                清除筛选
              </Button>
            ) : (
              <Button onClick={() => setCreateOpen(true)}>
                <Plus className="mr-2 size-4" />
                新建薪资构成
              </Button>
            )
          }
        />
      ) : (
        <>
          <CompositionTable
            compositions={compositions}
            selectedId={selected?.id ?? null}
            onSelect={(composition) => setSelectedId(composition.id)}
            onNewVersion={(composition) => setVersionComposition(composition)}
            onEdit={(composition) => setMetaComposition(composition)}
          />
          {selected && (
            <CompositionDetail
              composition={selected}
              versions={versionsQuery.data?.data ?? []}
              onNewVersion={() => setVersionComposition(selected)}
              onEdit={() => setMetaComposition(selected)}
            />
          )}
        </>
      )}

      <CompositionCreateForm
        open={createOpen}
        onOpenChange={setCreateOpen}
        companyId={companyId}
        onCreated={(composition) => setSelectedId(composition.id)}
      />
      <CompositionVersionForm
        open={versionComposition !== null}
        onOpenChange={(open) => {
          if (!open) setVersionComposition(null)
        }}
        composition={versionComposition}
        onCreated={() => setVersionComposition(null)}
      />
      <CompositionMetaForm
        open={metaComposition !== null}
        onOpenChange={(open) => {
          if (!open) setMetaComposition(null)
        }}
        composition={metaComposition}
        onUpdated={() => setMetaComposition(null)}
      />
    </div>
  )
}
