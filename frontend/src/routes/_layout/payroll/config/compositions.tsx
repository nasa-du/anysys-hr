import { createFileRoute } from "@tanstack/react-router"

import { CompositionWorkspace } from "@/components/Payroll/config/compositions/CompositionWorkspace"
import { PayrollConfigPage } from "@/components/Payroll/shared/PayrollPage"
import { useCompany } from "@/contexts/CompanyContext"

export const Route = createFileRoute("/_layout/payroll/config/compositions")({
  component: CompositionsPage,
  head: () => ({ meta: [{ title: "薪资构成 - AnySys" }] }),
})

const DESCRIPTION =
  "维护公司级薪资构成及不可变金额版本；岗位和核算快照引用当前最高版本。"

function CompositionsPage() {
  const { selectedCompanyId } = useCompany()

  return (
    <PayrollConfigPage title="薪资构成" description={DESCRIPTION}>
      {selectedCompanyId ? (
        <CompositionWorkspace
          key={selectedCompanyId}
          companyId={selectedCompanyId}
        />
      ) : null}
    </PayrollConfigPage>
  )
}
