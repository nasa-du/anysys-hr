import { useQuery } from "@tanstack/react-query"
import { Plus, Search } from "lucide-react"
import { useEffect, useRef, useState } from "react"

import { type CalcSchemePublic, PayrollCalcSchemesService } from "@/client"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { useCompany } from "@/contexts/CompanyContext"
import { getErrorMessage } from "@/lib/api-error"
import { useFormulaCatalog } from "../formulas/queries"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import { CalcSchemeCreateForm } from "./CalcSchemeCreateForm"
import { CalcSchemeDetail } from "./CalcSchemeDetail"
import { CalcSchemeEditForm } from "./CalcSchemeEditForm"
import { CalcSchemeTable } from "./CalcSchemeTable"
import {
  calcSchemeFormulasQueryKey,
  calcSchemeRevisionsQueryKey,
  calcSchemesQueryKey,
} from "./queries"

type StatusFilter = "all" | "active" | "inactive"

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: "all", label: "全部状态" },
  { value: "active", label: "启用" },
  { value: "inactive", label: "停用" },
]

export function CalcSchemesWorkspace() {
  const { selectedCompanyId } = useCompany()
  const companyId = selectedCompanyId ?? ""
  const catalogQuery = useFormulaCatalog(selectedCompanyId)
  const [keyword, setKeyword] = useState("")
  const [debouncedKeyword, setDebouncedKeyword] = useState("")
  const [status, setStatus] = useState<StatusFilter>("all")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [editScheme, setEditScheme] = useState<CalcSchemePublic | null>(null)
  const keepSelectionRef = useRef<string | null>(null)
  const [refreshToken, setRefreshToken] = useState(0)

  useEffect(() => {
    const timer = window.setTimeout(
      () => setDebouncedKeyword(keyword.trim()),
      300,
    )
    return () => window.clearTimeout(timer)
  }, [keyword])

  const schemesQuery = useQuery({
    queryKey: [
      ...calcSchemesQueryKey(companyId, {
        keyword: debouncedKeyword,
        status,
      }),
      refreshToken,
    ],
    queryFn: async () => {
      const response = await PayrollCalcSchemesService.readCalcSchemes({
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
    enabled: companyId !== "",
  })

  const schemes = schemesQuery.data?.data ?? []
  const count = schemesQuery.data?.count ?? 0
  const hasFilters = debouncedKeyword !== "" || status !== "all"

  useEffect(() => {
    if (keepSelectionRef.current) {
      if (schemes.some((item) => item.id === keepSelectionRef.current)) {
        keepSelectionRef.current = null
      }
      return
    }
    if (schemesQuery.isFetching) return
    if (schemes.length === 0) {
      setSelectedId(null)
      return
    }
    if (!schemes.some((item) => item.id === selectedId)) {
      setSelectedId(schemes[0].id)
    }
  }, [schemes, schemesQuery.isFetching, selectedId])

  const selected = schemes.find((item) => item.id === selectedId) ?? null

  const formulasQuery = useQuery({
    queryKey: [
      ...calcSchemeFormulasQueryKey(selected?.id ?? "none"),
      refreshToken,
    ],
    queryFn: async () => {
      const response = await PayrollCalcSchemesService.readCalcSchemeFormulas({
        path: { scheme_id: selected?.id ?? "" },
      })
      return response.data
    },
    enabled: selected !== null,
  })

  const revisionsQuery = useQuery({
    queryKey: [
      ...calcSchemeRevisionsQueryKey(selected?.id ?? "none"),
      refreshToken,
    ],
    queryFn: async () => {
      const response = await PayrollCalcSchemesService.readCalcSchemeRevisions({
        path: { scheme_id: selected?.id ?? "" },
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
    <div className="flex flex-col gap-4" data-testid="calc-schemes-page">
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative w-full lg:w-64">
          <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            className="pl-9"
            placeholder="搜索方案编码或名称"
            aria-label="搜索计算方案"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
        </div>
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
        {!schemesQuery.isLoading && !schemesQuery.isError && (
          <p className="text-sm text-muted-foreground">
            共 <span className="font-medium text-foreground">{count}</span>{" "}
            个方案
          </p>
        )}
        <Button
          className="ml-auto shrink-0"
          onClick={() => setCreateOpen(true)}
          data-testid="scheme-create-button"
        >
          <Plus className="mr-2 size-4" />
          新增计算方案
        </Button>
      </div>

      {schemesQuery.isLoading ? (
        <LoadingState />
      ) : schemesQuery.isError ? (
        <ErrorState
          message={getErrorMessage(schemesQuery.error)}
          onRetry={() => {
            void schemesQuery.refetch()
          }}
        />
      ) : schemes.length === 0 ? (
        <EmptyState
          title={hasFilters ? "没有匹配的计算方案" : "还没有计算方案"}
          message={
            hasFilters
              ? "尝试调整搜索关键词或筛选条件。"
              : "创建方案后，在岗位装配中为岗位选择方案。"
          }
          action={
            hasFilters ? (
              <Button variant="outline" onClick={clearFilters}>
                清除筛选
              </Button>
            ) : (
              <Button onClick={() => setCreateOpen(true)}>
                <Plus className="mr-2 size-4" />
                新增计算方案
              </Button>
            )
          }
        />
      ) : (
        <>
          <CalcSchemeTable
            schemes={schemes}
            selectedId={selected?.id ?? null}
            onSelect={(scheme) => setSelectedId(scheme.id)}
            onEdit={(scheme) => setEditScheme(scheme)}
          />
          {selected && (
            <CalcSchemeDetail
              key={selected.id}
              scheme={selected}
              formulas={formulasQuery.data}
              revisions={revisionsQuery.data?.data ?? []}
              companyId={companyId}
              catalog={catalogQuery.data}
              onEdit={() => setEditScheme(selected)}
              onChanged={() => setRefreshToken((value) => value + 1)}
            />
          )}
        </>
      )}

      <CalcSchemeCreateForm
        open={createOpen}
        onOpenChange={setCreateOpen}
        companyId={companyId}
        onCreated={(scheme) => {
          clearFilters()
          keepSelectionRef.current = scheme.id
          setSelectedId(scheme.id)
        }}
      />
      <CalcSchemeEditForm
        open={editScheme !== null}
        onOpenChange={(open) => {
          if (!open) setEditScheme(null)
        }}
        scheme={editScheme}
        onUpdated={() => {
          setEditScheme(null)
          setRefreshToken((value) => value + 1)
        }}
      />
    </div>
  )
}
