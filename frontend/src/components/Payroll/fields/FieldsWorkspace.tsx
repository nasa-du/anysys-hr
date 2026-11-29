import { useQuery } from "@tanstack/react-query"
import { Plus, Search } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"

import { type FieldDefPublic, PayrollFieldDefsService } from "@/client"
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
import {
  SALARY_FIELD_CALC_MODE_OPTIONS,
  SALARY_FIELD_CATEGORY_LABELS,
  SALARY_FIELD_CATEGORY_OPTIONS,
  type SalaryFieldCalcMode,
  type SalaryFieldCategory,
} from "@/lib/payroll-enums"
import { useFormulaCatalog } from "../formulas/queries"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import { FieldDefCreateForm } from "./FieldDefCreateForm"
import { FieldDefDetail } from "./FieldDefDetail"
import { FieldDefEditForm } from "./FieldDefEditForm"
import { FieldDefTable } from "./FieldDefTable"
import { fieldDefsQueryKey, fieldRevisionsQueryKey } from "./queries"

type StatusFilter = "all" | "active" | "inactive"
type VisibilityFilter = "all" | "visible" | "hidden"

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: "all", label: "全部状态" },
  { value: "active", label: "启用" },
  { value: "inactive", label: "停用" },
]

const VISIBILITY_OPTIONS: Array<{ value: VisibilityFilter; label: string }> = [
  { value: "all", label: "全部显示" },
  { value: "visible", label: "显示" },
  { value: "hidden", label: "隐藏" },
]

const CATEGORY_ORDER: SalaryFieldCategory[] = [
  "earning",
  "addon",
  "deduction",
  "total",
  "reference",
]

export function FieldsWorkspace() {
  const { selectedCompanyId } = useCompany()
  const companyId = selectedCompanyId ?? ""
  const catalogQuery = useFormulaCatalog(selectedCompanyId)
  const [keyword, setKeyword] = useState("")
  const [debouncedKeyword, setDebouncedKeyword] = useState("")
  const [category, setCategory] = useState("all")
  const [calcMode, setCalcMode] = useState("all")
  const [status, setStatus] = useState<StatusFilter>("all")
  const [visibility, setVisibility] = useState<VisibilityFilter>("all")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [editField, setEditField] = useState<FieldDefPublic | null>(null)
  const keepSelectionRef = useRef<string | null>(null)

  useEffect(() => {
    const timer = window.setTimeout(
      () => setDebouncedKeyword(keyword.trim()),
      300,
    )
    return () => window.clearTimeout(timer)
  }, [keyword])

  const fieldsQuery = useQuery({
    queryKey: fieldDefsQueryKey({
      keyword: debouncedKeyword,
      category,
      calcMode,
      status,
      visibility,
    }),
    queryFn: async () => {
      const response = await PayrollFieldDefsService.readFieldDefs({
        query: {
          skip: 0,
          limit: 500,
          keyword: debouncedKeyword || undefined,
          category:
            category === "all" ? undefined : (category as SalaryFieldCategory),
          calc_mode:
            calcMode === "all" ? undefined : (calcMode as SalaryFieldCalcMode),
          is_active: status === "all" ? undefined : status === "active",
          visible: visibility === "all" ? undefined : visibility === "visible",
        },
      })
      return response.data
    },
  })

  const fields = fieldsQuery.data?.data ?? []
  const count = fieldsQuery.data?.count ?? 0
  const hasFilters =
    debouncedKeyword !== "" ||
    category !== "all" ||
    calcMode !== "all" ||
    status !== "all" ||
    visibility !== "all"

  const categoryCounts = useMemo(() => {
    const counts = new Map<string, number>()
    for (const field of fields) {
      counts.set(field.category, (counts.get(field.category) ?? 0) + 1)
    }
    return counts
  }, [fields])

  useEffect(() => {
    if (keepSelectionRef.current) {
      if (fields.some((item) => item.id === keepSelectionRef.current)) {
        keepSelectionRef.current = null
      }
      return
    }
    if (fieldsQuery.isFetching) return
    if (fields.length === 0) {
      setSelectedId(null)
      return
    }
    if (!fields.some((item) => item.id === selectedId)) {
      setSelectedId(fields[0].id)
    }
  }, [fields, fieldsQuery.isFetching, selectedId])

  const selected = fields.find((item) => item.id === selectedId) ?? null

  const revisionsQuery = useQuery({
    queryKey: fieldRevisionsQueryKey(selected?.id ?? "none"),
    queryFn: async () => {
      const response = await PayrollFieldDefsService.readFieldDefRevisions({
        path: { field_def_id: selected?.id ?? "" },
        query: { skip: 0, limit: 500 },
      })
      return response.data
    },
    enabled: selected !== null,
  })

  const clearFilters = () => {
    setKeyword("")
    setCategory("all")
    setCalcMode("all")
    setStatus("all")
    setVisibility("all")
  }

  return (
    <div className="flex flex-col gap-4" data-testid="field-defs-page">
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative w-full lg:w-64">
          <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            className="pl-9"
            placeholder="搜索字段名或字段键"
            aria-label="搜索薪资字段"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
        </div>
        <Select value={category} onValueChange={setCategory}>
          <SelectTrigger className="w-full lg:w-[140px]" aria-label="类别筛选">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部类别</SelectItem>
            {SALARY_FIELD_CATEGORY_OPTIONS.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select value={calcMode} onValueChange={setCalcMode}>
          <SelectTrigger className="w-full lg:w-[130px]" aria-label="方式筛选">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部方式</SelectItem>
            {SALARY_FIELD_CALC_MODE_OPTIONS.map((option) => (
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
        <Select
          value={visibility}
          onValueChange={(value) => setVisibility(value as VisibilityFilter)}
        >
          <SelectTrigger className="w-full lg:w-[130px]" aria-label="显示筛选">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {VISIBILITY_OPTIONS.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button
          className="ml-auto shrink-0"
          onClick={() => setCreateOpen(true)}
          disabled={!catalogQuery.data}
          data-testid="field-create-button"
        >
          <Plus className="mr-2 size-4" />
          新增字段
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
        {!fieldsQuery.isLoading && !fieldsQuery.isError && (
          <p>
            共 <span className="font-medium text-foreground">{count}</span>{" "}
            个字段
          </p>
        )}
        {CATEGORY_ORDER.map((item) => (
          <span
            key={item}
            className="rounded-full border px-2 py-0.5 text-xs"
            data-testid={`field-category-${item}`}
          >
            {SALARY_FIELD_CATEGORY_LABELS[item]} {categoryCounts.get(item) ?? 0}
          </span>
        ))}
      </div>

      {fieldsQuery.isLoading ? (
        <LoadingState />
      ) : fieldsQuery.isError ? (
        <ErrorState
          message={getErrorMessage(fieldsQuery.error)}
          onRetry={() => {
            void fieldsQuery.refetch()
          }}
        />
      ) : fields.length === 0 ? (
        <EmptyState
          title={hasFilters ? "没有匹配的字段" : "还没有薪资字段"}
          message={
            hasFilters
              ? "尝试调整搜索关键词或筛选条件。"
              : "系统字段会在启动时自动创建。"
          }
          action={
            hasFilters ? (
              <Button variant="outline" onClick={clearFilters}>
                清除筛选
              </Button>
            ) : (
              <Button
                onClick={() => setCreateOpen(true)}
                disabled={!catalogQuery.data}
              >
                <Plus className="mr-2 size-4" />
                新增字段
              </Button>
            )
          }
        />
      ) : (
        <>
          <FieldDefTable
            fields={fields}
            selectedId={selected?.id ?? null}
            onSelect={(field) => setSelectedId(field.id)}
            onEdit={(field) => setEditField(field)}
          />
          {selected && (
            <FieldDefDetail
              field={selected}
              revisions={revisionsQuery.data?.data ?? []}
              companyId={companyId}
              catalog={catalogQuery.data}
              onEdit={() => setEditField(selected)}
            />
          )}
        </>
      )}

      <FieldDefCreateForm
        open={createOpen}
        onOpenChange={setCreateOpen}
        companyId={companyId}
        catalog={catalogQuery.data}
        onCreated={(field) => {
          clearFilters()
          keepSelectionRef.current = field.id
          setSelectedId(field.id)
        }}
      />
      <FieldDefEditForm
        open={editField !== null}
        onOpenChange={(open) => {
          if (!open) setEditField(null)
        }}
        field={editField}
        onUpdated={() => setEditField(null)}
      />
    </div>
  )
}
