import { createFileRoute } from "@tanstack/react-router"

import { PositionConfigWorkspace } from "@/components/Payroll/position-configs/PositionConfigWorkspace"
import { PayrollConfigPage } from "@/components/Payroll/shared/PayrollPage"
import { useCompany } from "@/contexts/CompanyContext"

export const Route = createFileRoute("/_layout/payroll/config/positions")({
  component: PositionsPage,
  head: () => ({ meta: [{ title: "岗位装配 - AnySys" }] }),
})

const DESCRIPTION =
  "为每个岗位装配一份薪资构成、计算方案与工作日参数；未装配岗位会阻断核算，并显示受影响员工。"

function PositionsPage() {
  const { selectedCompanyId } = useCompany()

  return (
    <PayrollConfigPage title="岗位装配" description={DESCRIPTION}>
      {selectedCompanyId ? (
        <PositionConfigWorkspace
          key={selectedCompanyId}
          companyId={selectedCompanyId}
        />
      ) : null}
    </PayrollConfigPage>
  )
}
