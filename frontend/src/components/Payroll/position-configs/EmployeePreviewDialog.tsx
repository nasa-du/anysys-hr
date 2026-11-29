import { useQuery } from "@tanstack/react-query"

import {
  type EmployeeStatus,
  EmployeesService,
  type PositionConfigPublic,
} from "@/client"
import { Badge } from "@/components/ui/badge"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { getErrorMessage } from "@/lib/api-error"
import { EMPLOYEE_STATUS_LABELS } from "@/lib/enums"
import { EmptyState, ErrorState, LoadingState } from "../shared/StateViews"
import { positionConfigEmployeesQueryKey } from "./queries"

/** The employee list defaults to current statuses; the preview includes all. */
const ALL_STATUSES: EmployeeStatus[] = ["active", "probation", "resigned"]

interface EmployeePreviewDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  position: PositionConfigPublic | null
}

/** Employee expansion preview through the existing employee list endpoint. */
export function EmployeePreviewDialog({
  open,
  onOpenChange,
  position,
}: EmployeePreviewDialogProps) {
  const employeesQuery = useQuery({
    queryKey: positionConfigEmployeesQueryKey(
      position?.company_id ?? "none",
      position?.position_id ?? "none",
    ),
    queryFn: async () => {
      if (!position) throw new Error("未选择岗位")
      const response = await EmployeesService.readEmployees({
        query: {
          company_id: position.company_id,
          position_id: position.position_id,
          status: ALL_STATUSES,
          skip: 0,
          limit: 500,
        },
      })
      return response.data
    },
    enabled: open && position !== null,
  })

  const employees = employeesQuery.data?.data ?? []
  const count = employeesQuery.data?.count ?? 0

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-h-[85vh] overflow-y-auto sm:max-w-2xl"
        data-testid="employee-preview-dialog"
      >
        <DialogHeader>
          <DialogTitle>
            员工展开预览 · {position?.position_name ?? ""}
          </DialogTitle>
          <DialogDescription>
            {position?.configured
              ? "该岗位已装配薪资，下列员工通过岗位获得这份配置。"
              : "该岗位未装配薪资，下列员工的薪资核算会被阻断；离职员工仅影响离职当月及以前。"}
          </DialogDescription>
        </DialogHeader>

        {employeesQuery.isLoading ? (
          <LoadingState rows={3} />
        ) : employeesQuery.isError ? (
          <ErrorState
            message={getErrorMessage(employeesQuery.error)}
            onRetry={() => {
              void employeesQuery.refetch()
            }}
          />
        ) : employees.length === 0 ? (
          <EmptyState
            title="该岗位暂无员工"
            message="新增员工并选择该岗位后会出现在这里。"
          />
        ) : (
          <div className="space-y-3">
            <p
              className="text-sm text-muted-foreground"
              data-testid="employee-preview-count"
            >
              共 <span className="font-medium text-foreground">{count}</span>{" "}
              名员工
            </p>
            <div
              className="overflow-hidden rounded-md border"
              data-testid="employee-preview-list"
            >
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b bg-muted/40 text-left">
                    <th className="px-3 py-2 font-medium">工号</th>
                    <th className="px-3 py-2 font-medium">姓名</th>
                    <th className="px-3 py-2 font-medium">部门</th>
                    <th className="px-3 py-2 font-medium">状态</th>
                  </tr>
                </thead>
                <tbody>
                  {employees.map((employee) => (
                    <tr
                      key={employee.id}
                      className="border-b last:border-0"
                      data-testid={`employee-preview-row-${employee.employee_no}`}
                    >
                      <td className="px-3 py-2 font-mono text-xs">
                        {employee.employee_no}
                      </td>
                      <td className="px-3 py-2 font-medium">{employee.name}</td>
                      <td className="px-3 py-2">{employee.dept_name}</td>
                      <td className="px-3 py-2">
                        <Badge
                          variant={
                            employee.status === "active"
                              ? "default"
                              : "secondary"
                          }
                        >
                          {EMPLOYEE_STATUS_LABELS[employee.status]}
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
