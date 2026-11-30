import { createFileRoute } from "@tanstack/react-router"

import { PayslipsTabs } from "@/components/Payroll/payslips/PayslipsTabs"
import {
  type PayslipSearch,
  validatePayslipSearch,
} from "@/components/Payroll/payslips/search"
import { PayrollMonthlyPage } from "@/components/Payroll/shared/PayrollPage"
import { useCompany } from "@/contexts/CompanyContext"

export const Route = createFileRoute("/_layout/payroll/payslips/")({
  component: PayslipsPage,
  validateSearch: validatePayslipSearch,
  head: () => ({ meta: [{ title: "工资条 - AnySys" }] }),
})

const DESCRIPTION = "按正式或预览口径查看工资条、部门汇总与异步导出作业。"

function PayslipsPage() {
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const { selectedCompanyId } = useCompany()

  const updateSearch = (patch: Partial<PayslipSearch>) => {
    void navigate({
      search: (prev) => ({ ...prev, ...patch }),
      replace: true,
    })
  }

  return (
    <PayrollMonthlyPage title="工资条" description={DESCRIPTION}>
      {selectedCompanyId ? (
        <PayslipsTabs
          companyId={selectedCompanyId}
          search={search}
          onSearchChange={updateSearch}
        />
      ) : undefined}
    </PayrollMonthlyPage>
  )
}
