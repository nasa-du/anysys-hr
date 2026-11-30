import { createFileRoute } from "@tanstack/react-router"

import { PayslipDetailWorkspace } from "@/components/Payroll/payslips/PayslipDetailWorkspace"
import {
  type PayslipSearch,
  validatePayslipSearch,
} from "@/components/Payroll/payslips/search"
import { PayrollMonthlyPage } from "@/components/Payroll/shared/PayrollPage"

export const Route = createFileRoute("/_layout/payroll/payslips/$employeeId")({
  component: PayslipDetailPage,
  validateSearch: validatePayslipSearch,
  head: () => ({ meta: [{ title: "工资条详情 - AnySys" }] }),
})

const DESCRIPTION =
  "单人工资条的正式或预览版式、字段分组与四项合计；下载由服务端生成 PDF。"

function PayslipDetailPage() {
  const { employeeId } = Route.useParams()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()

  const updateSearch = (patch: Partial<PayslipSearch>) => {
    void navigate({
      search: (prev) => ({ ...prev, ...patch }),
      replace: true,
    })
  }

  return (
    <PayrollMonthlyPage title="工资条详情" description={DESCRIPTION}>
      <PayslipDetailWorkspace
        employeeId={employeeId}
        search={search}
        onSearchChange={updateSearch}
      />
    </PayrollMonthlyPage>
  )
}
