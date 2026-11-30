import { readFile } from "node:fs/promises"

import { expect, type Page, test } from "@playwright/test"

import type { FieldDefPublic, SalaryFieldCategory } from "../src/client"
import {
  assemblePosition,
  calculateMonth,
  confirmMonth,
  confirmPayrollMonth,
  createCalcScheme,
  createCompany,
  createComposition,
  createDepartment,
  createEmployee,
  createFieldDef,
  createManualRosterEntry,
  createPosition,
  createShift,
  createWorkdayParam,
  importPunchText,
  lockMonth,
  payPayrollMonth,
  readAllFieldDefs,
  readPayrollExports,
  replaceCalcSchemeFormulas,
  tryCalculatePayrollMonth,
  unlockPayrollMonth,
  updatePayrollInput,
} from "./utils/api"
import { setActiveCompany } from "./utils/company"
import {
  randomCalcSchemeCode,
  randomCompanyCode,
  randomCompanyName,
  randomCompositionCode,
  randomDepartmentCode,
  randomEmployeeName,
  randomEmployeeNo,
  randomPositionCode,
  randomShiftCode,
  randomShiftName,
  randomWorkdayCode,
} from "./utils/random"

const MONTH = "2026-09"
const WORK_DATES = ["2026-09-01", "2026-09-05"]

const SUBTOTAL_CATEGORIES: Array<[string, SalaryFieldCategory]> = [
  ["normal_pay", "earning"],
  ["addon_sum", "addon"],
  ["deduct_sum", "deduction"],
]

/** Build subtotal overrides from the live catalog (other specs add fields). */
async function schemeFormulas() {
  const fields = await readAllFieldDefs()
  const active = (category: SalaryFieldCategory) =>
    fields
      .filter(
        (field: FieldDefPublic) =>
          field.is_active && field.category === category,
      )
      .map((field: FieldDefPublic) => field.field_key)
  return SUBTOTAL_CATEGORIES.flatMap(([fieldKey, category]) => {
    const keys = active(category)
    if (keys.length === 0) return []
    return [
      {
        field_key: fieldKey,
        formula: `ROUND(SUM(${keys.join(", ")}), 2)`,
      },
    ]
  })
}

async function configurePayroll(positionId: string, companyId: string) {
  const composition = await createComposition({
    company_id: companyId,
    comp_code: randomCompositionCode(),
    comp_name: "标准薪资构成",
  })
  const scheme = await createCalcScheme({
    company_id: companyId,
    calc_code: randomCalcSchemeCode(),
    calc_name: "标准计算方案",
  })
  await replaceCalcSchemeFormulas(
    scheme.id,
    scheme.revision_no,
    await schemeFormulas(),
  )
  const workday = await createWorkdayParam({
    company_id: companyId,
    workday_code: randomWorkdayCode(),
    workday_name: "标准工作日参数",
  })
  await assemblePosition({
    position_id: positionId,
    comp_id: composition.id,
    calc_scheme_id: scheme.id,
    workday_param_id: workday.id,
  })
}

type SeededPayslips = {
  companyId: string
  employeeIds: string[]
  employeeNos: string[]
  employeeNames: string[]
  visibleLabel: string
  hiddenLabel: string
}

/**
 * One isolated company, two employees, custom fields, and a successful
 * calculated month ready for the official/preview switcher.
 */
async function seedPayslipCompany(): Promise<SeededPayslips> {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  const department = await createDepartment({
    company_id: company.id,
    dept_code: randomDepartmentCode(),
    dept_name: "生产部",
  })
  const position = await createPosition({
    company_id: company.id,
    position_code: randomPositionCode(),
    position_name: "操作工",
    dept_id: department.id,
  })
  const suffix = Math.random().toString(36).slice(2, 8)
  const visible = await createFieldDef({
    field_key: `meal_${suffix}`,
    label: `餐补${suffix}`,
    category: "reference",
    default_formula: "300",
  })
  const hidden = await createFieldDef({
    field_key: `hidden_${suffix}`,
    label: `隐藏${suffix}`,
    category: "reference",
    default_formula: "999",
    visible: false,
  })

  const employees = [
    await createEmployee({
      employee_no: randomEmployeeNo(),
      name: randomEmployeeName(),
      dept_id: department.id,
      position_id: position.id,
      hire_date: "2025-01-01",
    }),
    await createEmployee({
      employee_no: randomEmployeeNo(),
      name: randomEmployeeName(),
      dept_id: department.id,
      position_id: position.id,
      hire_date: "2025-01-01",
    }),
  ]

  await configurePayroll(position.id, company.id)

  const shift = await createShift({
    company_id: company.id,
    shift_code: randomShiftCode(),
    shift_name: randomShiftName(),
  })
  for (const employee of employees) {
    for (const workDate of WORK_DATES) {
      await createManualRosterEntry({
        employee_id: employee.id,
        work_date: workDate,
        state: "work",
        shifts: [{ seq: 0, shift_id: shift.id }],
      })
    }
  }
  await importPunchText({
    company_id: company.id,
    month: MONTH,
    text: [
      "工号,考勤日期,打卡时间,打卡结果",
      ...employees.flatMap((employee) =>
        WORK_DATES.flatMap((workDate) => [
          `${employee.employee_no},${workDate},${workDate} 08:20,正常`,
          `${employee.employee_no},${workDate},${workDate} 17:35,正常`,
        ]),
      ),
    ].join("\n"),
  })
  await calculateMonth(company.id, MONTH)

  for (const [index, employee] of employees.entries()) {
    await updatePayrollInput(company.id, MONTH, employee.id, [
      { field_key: "phone_allowance", value: String(100 + index * 100) },
      { field_key: "social_this", value: "-800.00" },
      { field_key: "tax", value: "-300.00" },
    ])
  }

  await confirmMonth(company.id, MONTH)
  await lockMonth(company.id, MONTH)
  const error = await tryCalculatePayrollMonth(company.id, MONTH)
  expect(error).toBeNull()

  return {
    companyId: company.id,
    employeeIds: employees.map((employee) => employee.id),
    employeeNos: employees.map((employee) => employee.employee_no),
    employeeNames: employees.map((employee) => employee.name),
    visibleLabel: visible.label,
    hiddenLabel: hidden.label,
  }
}

async function openPayslips(page: Page, month = MONTH) {
  await page.goto(`/payroll/payslips?month=${month}`)
  await expect(
    page.getByRole("heading", { name: "工资条", exact: true }),
  ).toBeVisible()
  await expect(page.getByTestId("payslips-workspace")).toBeVisible()
}

async function openEmployee(page: Page, seeded: SeededPayslips, index = 0) {
  await page
    .getByTestId(`payslip-employee-${seeded.employeeNos[index]}`)
    .getByRole("link", { name: "查看工资条" })
    .click()
  await expect(
    page.getByRole("heading", { name: "工资条详情", exact: true }),
  ).toBeVisible()
  await expect(page.getByTestId("payslip-detail-workspace")).toBeVisible()
}

test("preview shows category groups, the four-cell summary, and downloads a PDF", async ({
  page,
}) => {
  const seeded = await seedPayslipCompany()
  await setActiveCompany(page, seeded.companyId)
  await openPayslips(page)

  // A calculated month allows preview only; official is disabled.
  await expect(page.getByTestId("payslip-mode-preview")).toBeEnabled()
  await expect(page.getByTestId("payslip-mode-official")).toBeDisabled()
  await expect(page.getByTestId("payslip-source-badge")).toContainText(
    "当前成功核算批次",
  )
  await expect(
    page.getByTestId(`payslip-employee-${seeded.employeeNos[0]}`),
  ).toBeVisible()

  await openEmployee(page, seeded)
  await expect(page).toHaveURL(/\/payroll\/payslips\/[^?]+\?.*mode=preview/)
  const status = page.getByTestId("payslip-status-bar")
  await expect(status).toContainText("未发放 · 预览")
  await expect(status).toContainText("已核算")
  await expect(status).not.toContainText("待重算")

  const document = page.getByTestId("payslip-document")
  const groups = [
    ["earning", "计薪项"],
    ["addon", "加减项"],
    ["deduction", "代扣项"],
    ["reference", "参考项"],
  ] as const
  for (const [category, label] of groups) {
    await expect(page.getByTestId(`payslip-group-${category}`)).toContainText(
      label,
    )
  }
  await expect(document).toContainText(seeded.visibleLabel)
  await expect(document).not.toContainText(seeded.hiddenLabel)
  await expect(page.getByTestId("payslip-summary-gross")).toContainText(
    "应发工资",
  )
  await expect(page.getByTestId("payslip-summary-social_this")).toContainText(
    "本期社保",
  )
  await expect(page.getByTestId("payslip-summary-social_this")).toContainText(
    "-800.00",
  )
  await expect(page.getByTestId("payslip-summary-tax")).toContainText(
    "本期个税",
  )
  await expect(page.getByTestId("payslip-summary-tax")).toContainText("-300.00")
  await expect(page.getByTestId("payslip-summary-net")).toContainText(
    "实发工资",
  )
  await expect(page.getByTestId("payslip-summary-net")).not.toContainText("—")

  const downloadPromise = page.waitForEvent("download")
  await page.getByTestId("payslip-download").click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toContain(`工资条-${MONTH}-`)
  expect(download.suggestedFilename()).toContain(seeded.employeeNos[0])
  await expect(page.getByTestId("payslip-mode-official")).toBeDisabled()
})

test("a paid month defaults to the frozen official snapshot", async ({
  page,
}) => {
  const seeded = await seedPayslipCompany()
  await confirmPayrollMonth(seeded.companyId, MONTH)
  await payPayrollMonth(seeded.companyId, MONTH)
  await setActiveCompany(page, seeded.companyId)
  await openPayslips(page)

  await expect(page.getByTestId("payslip-source-badge")).toContainText(
    "已发快照 v1",
  )
  await expect(page.getByTestId("payslip-mode-official")).toBeEnabled()
  await expect(page.getByTestId("payslip-mode-preview")).toBeDisabled()

  await openEmployee(page, seeded)
  await expect(page).toHaveURL(/mode=official/)
  const paidStatus = page.getByTestId("payslip-status-bar")
  await expect(paidStatus).toContainText("已发放")
  await expect(paidStatus).toContainText("发放日期")
  await expect(paidStatus).toContainText("已发快照 v1")
  await expect(page.getByTestId("payslip-document")).toContainText(
    seeded.visibleLabel,
  )

  const downloadPromise = page.waitForEvent("download")
  await page.getByTestId("payslip-download").click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toContain(`工资条-${MONTH}-`)

  // A paid month has no preview; an explicit preview link falls back.
  await page.goto(
    `/payroll/payslips/${seeded.employeeIds[0]}?month=${MONTH}&mode=preview`,
  )
  await expect(page.getByTestId("payslip-mode-fallback")).toBeVisible()
  await expect(page.getByTestId("payslip-status-bar")).toContainText("已发放")

  // Unlocking keeps the snapshot and makes the current run previewable, so
  // the same employee has both modes and the switch is interactive.
  await unlockPayrollMonth(seeded.companyId, MONTH, "补发调整")
  await page.goto(`/payroll/payslips/${seeded.employeeIds[0]}?month=${MONTH}`)
  const status = page.getByTestId("payslip-status-bar")
  const officialTab = page.getByTestId("payslip-mode-official")
  const previewTab = page.getByTestId("payslip-mode-preview")
  await expect(officialTab).toHaveAttribute("data-state", "active")
  await expect(previewTab).toBeEnabled()
  await expect(status).toContainText("已发放")

  await previewTab.click()
  await expect(page).toHaveURL(/mode=preview/)
  await expect(status).toContainText("未发放 · 预览")
  await expect(status).toContainText("已确认")

  await officialTab.click()
  await expect(page).toHaveURL(/mode=official/)
  await expect(status).toContainText("已发放")
  await expect(status).toContainText("已发快照 v1")
})

test("a month without a successful run explains why no payslip exists", async ({
  page,
}) => {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await setActiveCompany(page, company.id)
  await page.goto(`/payroll/payslips?month=${MONTH}`)
  await expect(
    page.getByRole("heading", { name: "工资条", exact: true }),
  ).toBeVisible()
  await expect(page.getByTestId("payslips-workspace")).toContainText(
    "该月份暂无可用工资条",
  )
  await expect(page.getByTestId("payslip-employee-table")).toHaveCount(0)
})

test("department summary tab shows the frozen tree and downloads Excel", async ({
  page,
}) => {
  const seeded = await seedPayslipCompany()
  await setActiveCompany(page, seeded.companyId)
  await openPayslips(page)

  await page.getByTestId("payslips-tab-summary").click()
  await expect(page.getByTestId("department-summary-panel")).toBeVisible()
  await expect(page.getByTestId("department-summary-source")).toContainText(
    "当前成功核算批次",
  )
  const table = page.getByTestId("department-summary-table")
  await expect(table).toContainText("生产部")
  await expect(page.getByTestId("department-summary-total")).toContainText(
    "公司合计",
  )

  const downloadPromise = page.waitForEvent("download")
  await page.getByTestId("department-summary-export").click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toBe(`部门汇总-${MONTH}.xlsx`)
  const summaryPath = await download.path()
  expect(summaryPath).not.toBeNull()
  if (summaryPath) {
    const content = await readFile(summaryPath)
    expect(content.subarray(0, 2).toString("latin1")).toBe("PK")
  }
})

test("batch export creates a ZIP job with progress, expiry, and download", async ({
  page,
}) => {
  const seeded = await seedPayslipCompany()
  await setActiveCompany(page, seeded.companyId)
  await openPayslips(page)

  await page.getByTestId("payslip-batch-export").click()
  await expect(page.getByTestId("batch-export-dialog")).toBeVisible()
  await page.getByTestId("batch-export-submit").click()

  // A successful creation switches to the export-job tab.
  await expect(page.getByTestId("export-jobs-panel")).toBeVisible()

  await expect
    .poll(
      async () => {
        const result = await readPayrollExports(seeded.companyId, MONTH)
        return (
          result.data.find(
            (job) =>
              job.export_type === "payslip_zip" && job.mode === "preview",
          )?.status ?? "missing"
        )
      },
      { timeout: 180_000, intervals: [1000, 2000, 5000] },
    )
    .toBe("succeeded")

  const result = await readPayrollExports(seeded.companyId, MONTH)
  const job = result.data.find(
    (item) => item.export_type === "payslip_zip" && item.mode === "preview",
  )
  expect(job).toBeDefined()
  if (!job) return

  await page
    .getByTestId("export-jobs-panel")
    .getByRole("button", { name: "刷新" })
    .click()
  const row = page.getByTestId(`export-job-${job.id}`)
  await expect(row).toBeVisible()
  await expect(page.getByTestId(`export-job-status-${job.id}`)).toContainText(
    "已完成",
  )
  await expect(page.getByTestId(`export-job-expiry-${job.id}`)).not.toHaveText(
    "—",
  )

  const downloadPromise = page.waitForEvent("download")
  await page.getByTestId(`export-job-download-${job.id}`).click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toBe(`工资条-${MONTH}.zip`)
  const artifactPath = await download.path()
  expect(artifactPath).not.toBeNull()
  if (artifactPath) {
    const content = await readFile(artifactPath)
    expect(content.subarray(0, 2).toString("latin1")).toBe("PK")
  }
})
