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
  createCostCenter,
  createDepartment,
  createEmployee,
  createManualRosterEntry,
  createPosition,
  createShift,
  createWorkdayParam,
  importPunchText,
  lockMonth,
  payPayrollMonth,
  readAllFieldDefs,
  replaceCalcSchemeFormulas,
  tryCalculatePayrollMonth,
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

/**
 * Other payroll specs create global custom fields. The calculation
 * consistency gate requires the subtotal formulas to include every active
 * field in their category, so build overrides from the live catalog.
 */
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

type SeededResults = {
  companyId: string
  employeeNos: string[]
  departmentName: string
  rootCostCenterId: string
}

/**
 * Build one isolated company with four employees across a department and
 * cost-center hierarchy, then run the real attendance → payroll flow.
 */
async function seedResultsCompany(): Promise<SeededResults> {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  const root = await createDepartment({
    company_id: company.id,
    dept_code: randomDepartmentCode(),
    dept_name: "总部",
  })
  const child = await createDepartment({
    company_id: company.id,
    dept_code: randomDepartmentCode(),
    dept_name: "生产部",
    parent_id: root.id,
  })
  const position = await createPosition({
    company_id: company.id,
    position_code: randomPositionCode(),
    position_name: "操作工",
    dept_id: root.id,
  })
  const rootCost = await createCostCenter({
    company_id: company.id,
    cost_org_code: `K${Math.random().toString(36).slice(2, 8).toUpperCase()}`,
    cost_org_name: "生产成本中心",
  })
  const childCost = await createCostCenter({
    company_id: company.id,
    cost_org_code: `K${Math.random().toString(36).slice(2, 8).toUpperCase()}`,
    cost_org_name: "一车间成本",
    parent_id: rootCost.id,
  })

  const specs = [
    { deptId: child.id, costOrgId: childCost.id, phone: "100.00" },
    { deptId: child.id, costOrgId: rootCost.id, phone: "200.00" },
    { deptId: root.id, costOrgId: rootCost.id, phone: "300.00" },
    { deptId: root.id, costOrgId: null, phone: "400.00" },
  ]
  const employees = []
  for (const spec of specs) {
    employees.push(
      await createEmployee({
        employee_no: randomEmployeeNo(),
        name: randomEmployeeName(),
        dept_id: spec.deptId,
        position_id: position.id,
        cost_org_id: spec.costOrgId,
        hire_date: "2025-01-01",
      }),
    )
  }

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
      { field_key: "phone_allowance", value: specs[index].phone },
    ])
  }

  await confirmMonth(company.id, MONTH)
  await lockMonth(company.id, MONTH)
  const error = await tryCalculatePayrollMonth(company.id, MONTH)
  expect(error).toBeNull()

  return {
    companyId: company.id,
    employeeNos: employees.map((employee) => employee.employee_no),
    departmentName: "生产部",
    rootCostCenterId: rootCost.id,
  }
}

async function openResults(page: Page, month = MONTH) {
  await page.goto(`/payroll/results?month=${month}`)
  await expect(
    page.getByRole("heading", { name: "工资列表", exact: true }),
  ).toBeVisible()
  await expect(page.getByTestId("results-workspace")).toBeVisible()
}

async function chooseDepartment(page: Page, name: string) {
  await page.getByLabel("部门筛选").click()
  await page.getByRole("option", { name: new RegExp(name) }).click()
}

test("lists dynamic columns, filters, totals, sorts, opens detail, and exports xlsx", async ({
  page,
}) => {
  const seeded = await seedResultsCompany()
  await setActiveCompany(page, seeded.companyId)
  const [first, second] = seeded.employeeNos

  await openResults(page)
  await expect(page.getByTestId("results-count")).toContainText("共 4 人")
  await expect(page.getByTestId("results-data-source")).toContainText(
    "当前成功核算批次",
  )
  await expect(page.getByTestId("payroll-status-badge")).toHaveText("已核算")
  const table = page.getByTestId("result-table")
  await expect(
    table.getByRole("columnheader", { name: "基本工资(实)" }),
  ).toBeVisible()
  await expect(
    table.getByRole("columnheader", { name: "应发工资" }),
  ).toBeVisible()
  await expect(
    table.getByRole("columnheader", { name: "实发工资" }),
  ).toBeVisible()
  await expect(page.getByTestId(`result-row-${first}`)).toBeVisible()
  await expect(page.getByTestId(`result-row-${second}`)).toBeVisible()
  await expect(page.getByTestId("result-totals-row")).toContainText(
    "合计 · 4 人",
  )

  // Department filter includes descendants.
  await chooseDepartment(page, "生产部")
  await expect(page.getByTestId("results-count")).toContainText("共 2 人")
  await expect(page.getByTestId(`result-row-${first}`)).toBeVisible()
  await expect(page).toHaveURL(/dept_id=/)

  // Restorable filter state: reloading the URL keeps the filtered list.
  await page.reload()
  await expect(page.getByTestId("results-count")).toContainText("共 2 人")

  await page.getByRole("button", { name: "清除筛选" }).first().click()
  await expect(page.getByTestId("results-count")).toContainText("共 4 人")

  await page.getByLabel("成本中心筛选").click()
  await page.getByRole("option", { name: /生产成本中心（含下级）/ }).click()
  await expect(page.getByTestId("results-count")).toContainText("共 3 人")
  await page.getByLabel("成本中心筛选").click()
  await page.getByRole("option", { name: "未分配", exact: true }).click()
  await expect(page.getByTestId("results-count")).toContainText("共 1 人")
  await expect(
    page.getByTestId(`result-row-${seeded.employeeNos[3]}`),
  ).toBeVisible()
  await page.getByRole("button", { name: "清除筛选" }).first().click()

  // Keyword and sorting.
  await page.getByLabel("搜索工号或姓名").fill(second)
  await expect(page.getByTestId("results-count")).toContainText("共 1 人")
  await page.getByLabel("搜索工号或姓名").fill("")
  await expect(page.getByTestId("results-count")).toContainText("共 4 人")
  await table.getByRole("button", { name: "实发工资" }).click()
  await expect(
    table.getByRole("columnheader", { name: "实发工资" }),
  ).toHaveAttribute("aria-sort", "ascending")
  const firstAsc = await table
    .getByTestId(/^result-row-/)
    .first()
    .getAttribute("data-testid")
  expect(firstAsc).toBe(`result-row-${first}`)
  await table.getByRole("button", { name: "实发工资" }).click()
  await expect(
    table.getByRole("columnheader", { name: "实发工资" }),
  ).toHaveAttribute("aria-sort", "descending")
  const firstDesc = await table
    .getByTestId(/^result-row-/)
    .first()
    .getAttribute("data-testid")
  expect(firstDesc).toBe(`result-row-${seeded.employeeNos[3]}`)
  await table.getByRole("button", { name: "工号" }).click()

  // Column settings hide one dynamic column without touching other columns.
  await page.getByTestId("results-column-settings").click()
  const columnDialog = page.getByTestId("column-settings-dialog")
  await expect(columnDialog).toBeVisible()
  await columnDialog.getByLabel("基本工资(实)").click()
  await columnDialog.getByRole("button", { name: "完成" }).click()
  await expect(
    page.getByRole("columnheader", { name: "基本工资(实)" }),
  ).toHaveCount(0)
  await expect(
    page.getByRole("columnheader", { name: "应发工资" }),
  ).toBeVisible()

  // Detail drawer explains sources, formulas, attendance, run, and checks.
  await page
    .getByTestId(`result-row-${first}`)
    .getByRole("button")
    .first()
    .click()
  const drawer = page.getByTestId("result-detail-drawer")
  await expect(drawer).toBeVisible()
  await expect(drawer).toContainText("基本工资(实)")
  await expect(page.getByTestId("detail-field-base_pay")).toContainText(
    "base_salary",
  )
  await expect(page.getByTestId("detail-field-base_pay")).toContainText("依赖")
  await expect(page.getByTestId("detail-kpi-social_this")).not.toContainText(
    "—",
  )
  await expect(page.getByTestId("detail-kpi-tax")).not.toContainText("—")
  await expect(page.getByTestId("detail-attendance")).toContainText("考勤来源")
  await expect(page.getByTestId("detail-run")).toContainText("配置快照版本")
  await expect(page.getByTestId("detail-consistency")).toContainText("通过")
  await page.keyboard.press("Escape")
  await expect(drawer).toHaveCount(0)

  // Manual input bumps the version and marks the list as needing recalculation.
  await page.getByTestId("results-manual-input").click()
  await expect(page.getByTestId("manual-input-list")).toBeVisible()
  await page.getByLabel("搜索员工").fill(first)
  await page
    .getByTestId(`input-row-${first}`)
    .getByRole("button", { name: "编辑" })
    .click()
  const form = page.getByTestId("manual-input-form")
  await form.getByLabel("话费").fill("123")
  await page.getByTestId("manual-input-save").click()
  await expect(page.getByText(/输入版本升至 v\d+/)).toBeVisible()
  await page.keyboard.press("Escape")
  await expect(page.getByTestId("results-notice-needs-recalc")).toBeVisible()

  // Excel export matches the current filters/sort and downloads a workbook.
  const downloadPromise = page.waitForEvent("download")
  await page.getByTestId("results-export").click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toContain("工资明细-2026-09.xlsx")
})

test("cost-center deep links preselect the filter and honor descendants", async ({
  page,
}) => {
  const seeded = await seedResultsCompany()
  await setActiveCompany(page, seeded.companyId)
  const [first, second, third, fourth] = seeded.employeeNos

  await page.goto(
    `/payroll/results?month=${MONTH}&cost_org_id=${seeded.rootCostCenterId}&include_descendants=true`,
  )
  await expect(page.getByTestId("results-count")).toContainText("共 3 人")
  await expect(page.getByTestId(`result-row-${first}`)).toBeVisible()
  await expect(page.getByTestId(`result-row-${fourth}`)).toHaveCount(0)
  await expect(page.getByLabel("成本中心筛选")).toContainText("生产成本中心")

  await page.goto(
    `/payroll/results?month=${MONTH}&cost_org_id=${seeded.rootCostCenterId}&include_descendants=false`,
  )
  await expect(page.getByTestId("results-count")).toContainText("共 2 人")
  await expect(page.getByTestId(`result-row-${second}`)).toBeVisible()
  await expect(page.getByTestId(`result-row-${third}`)).toBeVisible()
  await expect(page.getByTestId(`result-row-${first}`)).toHaveCount(0)

  await page.goto(`/payroll/results?month=${MONTH}&unassigned=true`)
  await expect(page.getByTestId("results-count")).toContainText("共 1 人")
  await expect(page.getByTestId(`result-row-${fourth}`)).toBeVisible()
  await expect(page.getByLabel("成本中心筛选")).toContainText("未分配")
})

test("a paid month reads the latest frozen snapshot", async ({ page }) => {
  const seeded = await seedResultsCompany()
  await confirmPayrollMonth(seeded.companyId, MONTH)
  await payPayrollMonth(seeded.companyId, MONTH)
  await setActiveCompany(page, seeded.companyId)

  await openResults(page)
  await expect(page.getByTestId("results-data-source")).toContainText(
    "已发快照 v1",
  )
  await expect(page.getByTestId("payroll-status-badge")).toHaveText("已发放")
  await expect(page.getByTestId("results-notice-snapshot")).toContainText(
    "已发快照 v1",
  )
  await expect(page.getByTestId("results-count")).toContainText("共 4 人")

  await page
    .getByTestId(`result-row-${seeded.employeeNos[0]}`)
    .getByRole("button")
    .first()
    .click()
  const drawer = page.getByTestId("result-detail-drawer")
  await expect(drawer).toBeVisible()
  await expect(drawer).toContainText("已发快照 v1")
})

test("a fresh company shows the empty results state with reasons", async ({
  page,
}) => {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await setActiveCompany(page, company.id)
  await page.goto(`/payroll/results?month=${MONTH}`)
  await expect(page.getByTestId("results-no-run")).toContainText("尚无记录")
  await expect(page.getByTestId("empty-state")).toContainText(
    "还没有可展示的薪资结果",
  )
  await expect(page.getByTestId("result-table")).toHaveCount(0)
  await page.getByTestId("results-no-run-manual").click()
  await expect(page.getByTestId("manual-input-list")).toBeVisible()
})
