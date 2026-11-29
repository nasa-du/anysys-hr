import { createFileRoute } from "@tanstack/react-router"

import { ResultsWorkspace } from "@/components/Payroll/results/ResultsWorkspace"
import {
  type ResultsSearch,
  validateResultsSearch,
} from "@/components/Payroll/results/search"
import { PayrollMonthlyPage } from "@/components/Payroll/shared/PayrollPage"
import { useCompany } from "@/contexts/CompanyContext"

export const Route = createFileRoute("/_layout/payroll/results")({
  component: ResultsPage,
  validateSearch: validateResultsSearch,
  head: () => ({ meta: [{ title: "工资列表 - AnySys" }] }),
})

const DESCRIPTION =
  "按薪资月份查看全员核算结果、动态字段与合计，并进入明细或手工输入。"

function ResultsPage() {
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const { selectedCompanyId } = useCompany()

  const updateSearch = (patch: Partial<ResultsSearch>) => {
    void navigate({
      search: (prev) => ({ ...prev, ...patch }),
      replace: true,
    })
  }

  return (
    <PayrollMonthlyPage title="工资列表" description={DESCRIPTION}>
      {selectedCompanyId ? (
        <ResultsWorkspace
          companyId={selectedCompanyId}
          search={search}
          onSearchChange={updateSearch}
        />
      ) : undefined}
    </PayrollMonthlyPage>
  )
}
