import { useQuery } from "@tanstack/react-query"
import { ArrowLeft, Pencil, Search } from "lucide-react"
import { useEffect, useMemo, useState } from "react"

import {
  DepartmentsService,
  type DepartmentTreeNode,
  type PayrollInputPublic,
  PositionsService,
} from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { LoadingButton } from "@/components/ui/loading-button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import useCustomToast from "@/hooks/useCustomToast"
import { getErrorDetail, getErrorMessage } from "@/lib/api-error"
import { PAYROLL_INPUT_SOURCE_LABELS } from "@/lib/payroll-enums"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import {
  usePayrollInput,
  usePayrollInputs,
  useUpdatePayrollInput,
} from "./queries"

const PAGE_SIZE = 50

interface ManualInputDrawerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  companyId: string
  month: string
  editable: boolean
}

export function ManualInputDrawer({
  open,
  onOpenChange,
  companyId,
  month,
  editable,
}: ManualInputDrawerProps) {
  const [keyword, setKeyword] = useState("")
  const [debouncedKeyword, setDebouncedKeyword] = useState("")
  const [deptId, setDeptId] = useState("all")
  const [positionId, setPositionId] = useState("all")
  const [page, setPage] = useState(0)
  const [selectedEmployeeId, setSelectedEmployeeId] = useState<string | null>(
    null,
  )

  useEffect(() => {
    if (!open) {
      setSelectedEmployeeId(null)
      return
    }
    setKeyword("")
    setDebouncedKeyword("")
    setDeptId("all")
    setPositionId("all")
    setPage(0)
    setSelectedEmployeeId(null)
  }, [open])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedKeyword(keyword.trim())
      setPage(0)
    }, 300)
    return () => window.clearTimeout(timer)
  }, [keyword])

  const departmentsQuery = useQuery({
    queryKey: ["payroll", "imports", "departments", companyId],
    queryFn: async () => {
      const response = await DepartmentsService.readDepartmentTree({
        query: { company_id: companyId },
      })
      return response.data.data
    },
    enabled: open,
  })
  const positionsQuery = useQuery({
    queryKey: ["payroll", "imports", "positions", companyId],
    queryFn: async () => {
      const response = await PositionsService.readPositions({
        query: { company_id: companyId, skip: 0, limit: 500 },
      })
      return response.data.data
    },
    enabled: open,
  })
  const listQuery = usePayrollInputs(
    companyId,
    month,
    {
      deptId: deptId === "all" ? "" : deptId,
      positionId: positionId === "all" ? "" : positionId,
      keyword: debouncedKeyword,
      skip: page * PAGE_SIZE,
      limit: PAGE_SIZE,
    },
    open && selectedEmployeeId === null,
  )

  const departments = useMemo(
    () => flattenDepartments(departmentsQuery.data ?? []),
    [departmentsQuery.data],
  )
  const positions = positionsQuery.data ?? []
  const rows = listQuery.data?.data ?? []
  const count = listQuery.data?.count ?? 0
  const totalPages = Math.max(1, Math.ceil(count / PAGE_SIZE))

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="flex w-full flex-col gap-0 overflow-y-auto sm:max-w-4xl">
        <SheetHeader>
          <SheetTitle>手工录入 · {month}</SheetTitle>
          <SheetDescription>
            按部门、岗位或姓名查找员工，直接录入可导入字段。每次保存都会提升输入版本；清空按
            0 写入。
          </SheetDescription>
        </SheetHeader>
        <div className="flex flex-col gap-4 px-4 pb-6">
          {selectedEmployeeId ? (
            <ManualInputForm
              companyId={companyId}
              month={month}
              employeeId={selectedEmployeeId}
              editable={editable}
              onBack={() => {
                setSelectedEmployeeId(null)
                void listQuery.refetch()
              }}
            />
          ) : (
            <div className="space-y-3" data-testid="manual-input-list">
              <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
                <div className="relative sm:w-56">
                  <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    className="pl-9"
                    placeholder="搜索工号或姓名"
                    aria-label="搜索员工"
                    value={keyword}
                    onChange={(event) => setKeyword(event.target.value)}
                  />
                </div>
                <Select
                  value={deptId}
                  onValueChange={(value) => {
                    setDeptId(value)
                    setPage(0)
                  }}
                >
                  <SelectTrigger
                    className="w-full sm:w-[180px]"
                    aria-label="部门筛选"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部部门</SelectItem>
                    {departments.map((department) => (
                      <SelectItem key={department.id} value={department.id}>
                        {department.depth > 0 ? "　" : ""}
                        {department.dept_name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Select
                  value={positionId}
                  onValueChange={(value) => {
                    setPositionId(value)
                    setPage(0)
                  }}
                >
                  <SelectTrigger
                    className="w-full sm:w-[180px]"
                    aria-label="岗位筛选"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部岗位</SelectItem>
                    {positions.map((position) => (
                      <SelectItem key={position.id} value={position.id}>
                        {position.position_name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              {!editable && (
                <div className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive">
                  当前薪资月份已确认或发放，不能修改输入。
                </div>
              )}

              {listQuery.isLoading ? (
                <LoadingState rows={3} />
              ) : listQuery.isError ? (
                <ErrorState
                  onRetry={() => {
                    void listQuery.refetch()
                  }}
                />
              ) : rows.length === 0 ? (
                <EmptyState
                  title="没有匹配的员工"
                  message="调整筛选条件，或先在员工管理中维护在册员工。"
                />
              ) : (
                <div className="overflow-x-auto rounded-md border">
                  <table className="w-full min-w-[640px] text-sm">
                    <thead>
                      <tr className="border-b bg-muted/40 text-left">
                        <th className="px-3 py-2">工号</th>
                        <th className="px-3 py-2">姓名</th>
                        <th className="px-3 py-2">部门</th>
                        <th className="px-3 py-2">岗位</th>
                        <th className="px-3 py-2">操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((row) => (
                        <tr
                          key={row.employee_id}
                          className="border-b last:border-0"
                          data-testid={`input-row-${row.employee_no}`}
                        >
                          <td className="px-3 py-2 font-mono text-xs">
                            {row.employee_no}
                          </td>
                          <td className="px-3 py-2">{row.employee_name}</td>
                          <td className="px-3 py-2">{row.dept_name}</td>
                          <td className="px-3 py-2">{row.position_name}</td>
                          <td className="px-3 py-2">
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              onClick={() =>
                                setSelectedEmployeeId(row.employee_id)
                              }
                            >
                              <Pencil className="mr-1 size-3" />
                              编辑
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="flex items-center justify-between text-sm text-muted-foreground">
                <span>
                  共 {count} 人 · 输入版本 v{listQuery.data?.input_version ?? 0}
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={page === 0}
                    onClick={() => setPage((value) => Math.max(0, value - 1))}
                  >
                    上一页
                  </Button>
                  <span>
                    {page + 1} / {totalPages}
                  </span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={page + 1 >= totalPages}
                    onClick={() => setPage((value) => value + 1)}
                  >
                    下一页
                  </Button>
                </div>
              </div>
            </div>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}

interface FlattenedDepartment {
  id: string
  dept_name: string
  depth: number
}

function flattenDepartments(
  nodes: DepartmentTreeNode[],
  depth = 0,
): FlattenedDepartment[] {
  const rows: FlattenedDepartment[] = []
  for (const node of nodes) {
    rows.push({ id: node.id, dept_name: node.dept_name, depth })
    rows.push(...flattenDepartments(node.children ?? [], depth + 1))
  }
  return rows
}

interface ManualInputFormProps {
  companyId: string
  month: string
  employeeId: string
  editable: boolean
  onBack: () => void
}

function ManualInputForm({
  companyId,
  month,
  employeeId,
  editable,
  onBack,
}: ManualInputFormProps) {
  const { showErrorToast, showSuccessToast } = useCustomToast()
  const detailQuery = usePayrollInput(companyId, month, employeeId)
  const updateMutation = useUpdatePayrollInput(companyId, month, employeeId)
  const detail = detailQuery.data
  const [values, setValues] = useState<Record<string, string>>({})
  const [initial, setInitial] = useState<Record<string, string>>({})
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [warnings, setWarnings] = useState<PayrollInputPublic["warnings"]>([])

  useEffect(() => {
    if (!detail) return
    const next = Object.fromEntries(
      detail.fields.map((field) => [field.field_key, field.value]),
    )
    setValues(next)
    setInitial(next)
    setFieldErrors({})
    setWarnings([])
  }, [detail])

  const changed = Object.entries(values).filter(
    ([key, value]) => value !== initial[key],
  )

  const save = async () => {
    if (!detail || !editable) return
    if (changed.length === 0) {
      showErrorToast("没有需要保存的修改。")
      return
    }
    setFieldErrors({})
    try {
      const result = await updateMutation.mutateAsync(
        changed.map(([field_key, value]) => ({
          field_key,
          value: value.trim() === "" ? null : value,
        })),
      )
      setWarnings(result.warnings)
      const next = Object.fromEntries(
        result.fields.map((field) => [field.field_key, field.value]),
      )
      setValues(next)
      setInitial(next)
      showSuccessToast(
        `手工输入已保存，输入版本升至 v${result.input_version}；请重新核算。`,
      )
    } catch (error) {
      const errorDetail = getErrorDetail(error)
      if (errorDetail?.field_errors) setFieldErrors(errorDetail.field_errors)
      showErrorToast(errorDetail?.message ?? getErrorMessage(error))
    }
  }

  if (detailQuery.isLoading) return <LoadingState rows={4} />
  if (detailQuery.isError || !detail) {
    return (
      <ErrorState
        onRetry={() => {
          void detailQuery.refetch()
        }}
      />
    )
  }

  return (
    <div className="space-y-4" data-testid="manual-input-form">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Button type="button" variant="ghost" size="sm" onClick={onBack}>
            <ArrowLeft className="mr-1 size-4" />
            返回列表
          </Button>
          <span className="font-medium">
            {detail.employee.employee_no} · {detail.employee.employee_name}
          </span>
          <Badge variant="secondary">输入版本 v{detail.input_version}</Badge>
        </div>
        <span className="text-sm text-muted-foreground">
          {detail.employee.dept_name} · {detail.employee.position_name}
        </span>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {detail.fields.map((field) => (
          <div key={field.field_key} className="space-y-1">
            <div className="flex items-center justify-between gap-2">
              <label
                className="text-sm font-medium"
                htmlFor={`input-${field.field_key}`}
              >
                {field.label}
              </label>
              {field.source && (
                <Badge variant="outline" className="text-xs">
                  {PAYROLL_INPUT_SOURCE_LABELS[field.source]}
                </Badge>
              )}
            </div>
            <Input
              id={`input-${field.field_key}`}
              aria-label={field.label}
              inputMode="decimal"
              value={values[field.field_key] ?? ""}
              onChange={(event) =>
                setValues((current) => ({
                  ...current,
                  [field.field_key]: event.target.value,
                }))
              }
            />
            {fieldErrors[field.field_key] && (
              <p className="text-xs text-destructive">
                {fieldErrors[field.field_key]}
              </p>
            )}
          </div>
        ))}
      </div>

      {warnings.length > 0 && (
        <div className="space-y-1 rounded-md border border-amber-500/40 bg-amber-500/5 px-3 py-2 text-sm">
          {warnings.map((warning) => (
            <div key={`${warning.field_key}-${warning.code}`}>
              {warning.message}
            </div>
          ))}
        </div>
      )}

      <div className="flex justify-end gap-2 border-t pt-3">
        <Button
          type="button"
          variant="outline"
          onClick={onBack}
          disabled={updateMutation.isPending}
        >
          取消
        </Button>
        <LoadingButton
          type="button"
          loading={updateMutation.isPending}
          disabled={!editable || changed.length === 0}
          onClick={() => {
            void save()
          }}
          data-testid="manual-input-save"
        >
          保存
        </LoadingButton>
      </div>
    </div>
  )
}
