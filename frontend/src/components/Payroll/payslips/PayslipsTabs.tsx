import { useState } from "react"

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { DepartmentSummaryPanel } from "./DepartmentSummaryPanel"
import { ExportJobsPanel } from "./ExportJobsPanel"
import { PayslipsWorkspace } from "./PayslipsWorkspace"
import type { PayslipSearch } from "./search"

interface PayslipsTabsProps {
  companyId: string
  search: PayslipSearch
  onSearchChange: (patch: Partial<PayslipSearch>) => void
}

/**
 * The 工资条 page's three views: the per-employee payslip picker and batch
 * creation, the frozen-path department summary, and the async export jobs.
 */
export function PayslipsTabs({
  companyId,
  search,
  onSearchChange,
}: PayslipsTabsProps) {
  const [tab, setTab] = useState("payslips")

  return (
    <Tabs
      value={tab}
      onValueChange={setTab}
      className="gap-4"
      data-testid="payslips-tabs"
    >
      <TabsList className="w-full max-w-md">
        <TabsTrigger value="payslips" data-testid="payslips-tab-slips">
          工资条
        </TabsTrigger>
        <TabsTrigger value="summary" data-testid="payslips-tab-summary">
          部门汇总
        </TabsTrigger>
        <TabsTrigger value="exports" data-testid="payslips-tab-exports">
          导出作业
        </TabsTrigger>
      </TabsList>

      <TabsContent value="payslips">
        <PayslipsWorkspace
          companyId={companyId}
          search={search}
          onSearchChange={onSearchChange}
          onExportCreated={() => setTab("exports")}
        />
      </TabsContent>
      <TabsContent value="summary">
        <DepartmentSummaryPanel companyId={companyId} />
      </TabsContent>
      <TabsContent value="exports">
        <ExportJobsPanel companyId={companyId} />
      </TabsContent>
    </Tabs>
  )
}
