import { useQuery } from "@tanstack/react-query"
import { Search, X } from "lucide-react"
import { useEffect, useMemo, useState } from "react"

import {
  CostCentersService,
  type CostCenterTreeNode,
  DepartmentsService,
  type DepartmentTreeNode,
  PositionsService,
} from "@/client"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import type { ResultFilters as ResultFiltersValue } from "./queries"

interface Option {
  id: string
  label: string
  depth: number
}

function flattenDepartments(nodes: DepartmentTreeNode[], depth = 0): Option[] {
  const rows: Option[] = []
  for (const node of nodes) {
    rows.push({
      id: node.id,
      label: `${node.dept_code} · ${node.dept_name}`,
      depth,
    })
    rows.push(...flattenDepartments(node.children ?? [], depth + 1))
  }
  return rows
}

function flattenCostCenters(nodes: CostCenterTreeNode[], depth = 0): Option[] {
  const rows: Option[] = []
  for (const node of nodes) {
    rows.push({
      id: node.id,
      label: `${node.cost_org_code} · ${node.cost_org_name}`,
      depth,
    })
    rows.push(...flattenCostCenters(node.children ?? [], depth + 1))
  }
  return rows
}

interface ResultFiltersProps {
  companyId: string
  value: ResultFiltersValue
  onChange: (patch: Partial<ResultFiltersValue>) => void
  disabled?: boolean
}

/** Department (descendants), position, cost-center (descendants), keyword. */
export function ResultFilters({
  companyId,
  value,
  onChange,
  disabled = false,
}: ResultFiltersProps) {
  const departmentsQuery = useQuery({
    queryKey: ["payroll", "results", "departments", companyId],
    queryFn: async () => {
      const response = await DepartmentsService.readDepartmentTree({
        query: { company_id: companyId },
      })
      return response.data.data
    },
    enabled: Boolean(companyId),
    staleTime: 60_000,
  })
  const positionsQuery = useQuery({
    queryKey: ["payroll", "results", "positions", companyId],
    queryFn: async () => {
      const response = await PositionsService.readPositions({
        query: { company_id: companyId, skip: 0, limit: 500 },
      })
      return response.data.data
    },
    enabled: Boolean(companyId),
    staleTime: 60_000,
  })
  const costCentersQuery = useQuery({
    queryKey: ["payroll", "results", "cost-centers", companyId],
    queryFn: async () => {
      const response = await CostCentersService.readCostCenterTree({
        query: { company_id: companyId },
      })
      return response.data.data
    },
    enabled: Boolean(companyId),
    staleTime: 60_000,
  })

  const departments = useMemo(
    () => flattenDepartments(departmentsQuery.data ?? []),
    [departmentsQuery.data],
  )
  const positions = positionsQuery.data ?? []
  const costCenters = useMemo(
    () => flattenCostCenters(costCentersQuery.data ?? []),
    [costCentersQuery.data],
  )
  const selectedCost = value.unassigned
    ? "unassigned"
    : (value.costOrgId ?? "all")
  const selectedCostKnown =
    selectedCost === "all" ||
    selectedCost === "unassigned" ||
    costCenters.some((option) => option.id === selectedCost)

  const [keyword, setKeyword] = useState(value.keyword ?? "")
  useEffect(() => {
    setKeyword(value.keyword ?? "")
  }, [value.keyword])
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const next = keyword.trim()
      if (next === (value.keyword ?? "")) return
      onChange({ keyword: next || undefined })
    }, 300)
    return () => window.clearTimeout(timer)
  }, [keyword, onChange, value.keyword])

  const active =
    Boolean(value.deptId) ||
    Boolean(value.positionId) ||
    Boolean(value.costOrgId) ||
    Boolean(value.unassigned) ||
    Boolean(value.keyword)

  return (
    <div
      className="flex flex-col gap-3 rounded-lg border bg-card p-3"
      data-testid="result-filters"
    >
      <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-end">
        <div className="grid gap-1 sm:w-[220px]">
          <Label
            className="text-xs text-muted-foreground"
            htmlFor="result-dept"
          >
            部门（含下级）
          </Label>
          <Select
            value={value.deptId ?? "all"}
            disabled={disabled}
            onValueChange={(next) =>
              onChange({ deptId: next === "all" ? undefined : next })
            }
          >
            <SelectTrigger id="result-dept" aria-label="部门筛选">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部部门（含下级）</SelectItem>
              {departments.map((option) => (
                <SelectItem key={option.id} value={option.id}>
                  {option.depth > 0 ? "　".repeat(option.depth) : ""}
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="grid gap-1 sm:w-[200px]">
          <Label
            className="text-xs text-muted-foreground"
            htmlFor="result-position"
          >
            岗位
          </Label>
          <Select
            value={value.positionId ?? "all"}
            disabled={disabled}
            onValueChange={(next) =>
              onChange({ positionId: next === "all" ? undefined : next })
            }
          >
            <SelectTrigger id="result-position" aria-label="岗位筛选">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部岗位</SelectItem>
              {positions.map((position) => (
                <SelectItem key={position.id} value={position.id}>
                  {position.position_code} · {position.position_name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="grid gap-1 sm:w-[240px]">
          <Label
            className="text-xs text-muted-foreground"
            htmlFor="result-cost"
          >
            成本中心（含下级）/ 未分配
          </Label>
          <Select
            value={selectedCost}
            disabled={disabled}
            onValueChange={(next) => {
              if (next === "all") {
                onChange({
                  costOrgId: undefined,
                  unassigned: undefined,
                  includeDescendants: undefined,
                })
              } else if (next === "unassigned") {
                onChange({
                  costOrgId: undefined,
                  unassigned: true,
                  includeDescendants: undefined,
                })
              } else {
                onChange({
                  costOrgId: next,
                  unassigned: undefined,
                  includeDescendants: value.includeDescendants ?? true,
                })
              }
            }}
          >
            <SelectTrigger id="result-cost" aria-label="成本中心筛选">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部成本中心（含下级）</SelectItem>
              <SelectItem value="unassigned">未分配</SelectItem>
              {!selectedCostKnown && (
                <SelectItem value={selectedCost}>已选成本中心</SelectItem>
              )}
              {costCenters.map((option) => (
                <SelectItem key={option.id} value={option.id}>
                  {option.depth > 0 ? "　".repeat(option.depth) : ""}
                  {option.label}（含下级）
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        {value.costOrgId && !value.unassigned && (
          <label
            className="flex items-center gap-2 pb-2 text-sm"
            htmlFor="result-include-descendants"
          >
            <Checkbox
              id="result-include-descendants"
              checked={value.includeDescendants ?? true}
              disabled={disabled}
              onCheckedChange={(checked) =>
                onChange({ includeDescendants: checked === true })
              }
            />
            含下级
          </label>
        )}

        <div className="relative sm:w-56">
          <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            className="pl-9"
            placeholder="搜索工号或姓名"
            aria-label="搜索工号或姓名"
            value={keyword}
            disabled={disabled}
            onChange={(event) => setKeyword(event.target.value)}
          />
        </div>

        {active && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={disabled}
            onClick={() => {
              setKeyword("")
              onChange({
                deptId: undefined,
                positionId: undefined,
                costOrgId: undefined,
                includeDescendants: undefined,
                unassigned: undefined,
                keyword: undefined,
              })
            }}
          >
            <X className="mr-1 size-4" />
            清除筛选
          </Button>
        )}
      </div>
    </div>
  )
}
