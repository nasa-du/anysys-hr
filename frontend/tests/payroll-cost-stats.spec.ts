import { expect, type Page, test } from "@playwright/test"

import type { FieldDefPublic, SalaryFieldCategory } from "../src/client"
import {
  assemblePosition,
  calculateMonth,
  confirmMonth,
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
  payrollGrossForCostCenter,
  payrollGrossTotal,
  readAllFieldDefs,
  replaceCalcSchemeFormulas,
  tryCalculatePayrollMonth,
  updateCostCenter,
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

type SeededCostCompany = {
  companyId: string
  employeeNos: string[]
  rootCode: string
  childCode: string
  emptyCode: string
  totalGross: string
  companyBudget: string
}

function money(value: string | number): string {
  return new Intl.NumberFormat("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Number(value))
}

/**
 * One isolated company with four employees: one in a child cost center, two
 * under its root, and one unassigned. Root budget is set to its exact gross
 * (100% → over budget); child budget is twice its gross with a 50% warning
 * line (exactly near-warning); an empty root keeps a normal zero row.
 */
async function seedCostCompany(): Promise<SeededCostCompany> {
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
    budget: "0.00",
    order_no: 0,
  })
  const childCost = await createCostCenter({
    company_id: company.id,
    cost_org_code: `K${Math.random().toString(36).slice(2, 8).toUpperCase()}`,
    cost_org_name: "一车间成本",
    parent_id: rootCost.id,
    budget: "0.00",
    order_no: 0,
  })
  const emptyCost = await createCostCenter({
    company_id: company.id,
    cost_org_code: `K${Math.random().toString(36).slice(2, 8).toUpperCase()}`,
    cost_org_name: "待启用成本中心",
    budget: "3000.00",
    order_no: 1,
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

  const rootGross = await payrollGrossForCostCenter(
    company.id,
    MONTH,
    rootCost.id,
  )
  const childGross = await payrollGrossForCostCenter(
    company.id,
    MONTH,
    childCost.id,
  )
  const totalGross = await payrollGrossTotal(company.id, MONTH)
  expect(Number(rootGross)).toBeGreaterThan(0)
  expect(Number(childGross)).toBeGreaterThan(0)

  await updateCostCenter(rootCost.id, {
    budget: rootGross,
    warn_pct: 85,
  })
  await updateCostCenter(childCost.id, {
    budget: (Number(childGross) * 2).toFixed(2),
    warn_pct: 50,
  })

  return {
    companyId: company.id,
    employeeNos: employees.map((employee) => employee.employee_no),
    rootCode: rootCost.cost_org_code,
    childCode: childCost.cost_org_code,
    emptyCode: emptyCost.cost_org_code,
    totalGross,
    companyBudget: (Number(rootGross) + 3000).toFixed(2),
  }
}

async function openCostStats(page: Page, month = MONTH) {
  await page.goto(`/payroll/cost-stats?month=${month}`)
  await expect(
    page.getByRole("heading", { name: "成本统计", exact: true }),
  ).toBeVisible()
  await expect(page.getByTestId("cost-stats-workspace")).toBeVisible()
}

test("shows company KPIs, the frozen tree, unassigned, and three-state budgets", async ({
  page,
}) => {
  const seeded = await seedCostCompany()
  await setActiveCompany(page, seeded.companyId)
  await openCostStats(page)

  await expect(page.getByTestId("cost-stats-data-source")).toContainText(
    "当前成功核算批次",
  )
  await expect(
    page
      .getByTestId("cost-stats-workspace")
      .getByTestId("payroll-status-badge"),
  ).toHaveText("已核算")

  await expect(page.getByTestId("cost-kpi-headcount")).toContainText("4")
  await expect(page.getByTestId("cost-kpi-gross")).toContainText(
    money(seeded.totalGross),
  )
  await expect(page.getByTestId("cost-kpi-budget")).toContainText(
    money(seeded.companyBudget),
  )
  await expect(page.getByTestId("cost-kpi-rate")).toContainText("%")
  await expect(page.getByTestId("cost-kpi-alerts")).toContainText("2 个")
  await expect(page.getByTestId("cost-kpi-alerts")).toContainText("接近预警 1")
  await expect(page.getByTestId("cost-kpi-alerts")).toContainText("超预算 1")

  const rootRow = page.getByTestId(`cost-row-${seeded.rootCode}`)
  await expect(rootRow).toContainText("生产成本中心")
  await expect(
    rootRow.getByTestId(`cost-budget-${seeded.rootCode}`),
  ).toHaveAttribute("data-status", "over")
  await expect(rootRow).toContainText("超预算")
  await expect(rootRow).toContainText("100.0%")
  await expect(
    page.getByTestId(`cost-headcount-${seeded.rootCode}`),
  ).toHaveText("3")

  const childRow = page.getByTestId(`cost-row-${seeded.childCode}`)
  await expect(childRow).toContainText("一车间成本")
  await expect(
    childRow.getByTestId(`cost-budget-${seeded.childCode}`),
  ).toHaveAttribute("data-status", "warn")
  await expect(childRow).toContainText("接近预警")
  await expect(childRow).toContainText("50.0%")

  const emptyRow = page.getByTestId(`cost-row-${seeded.emptyCode}`)
  await expect(emptyRow).toContainText("待启用成本中心")
  await expect(
    emptyRow.getByTestId(`cost-budget-${seeded.emptyCode}`),
  ).toHaveAttribute("data-status", "normal")
  await expect(emptyRow).toContainText("正常")
  await expect(emptyRow).toContainText("0.0%")

  const unassigned = page.getByTestId("cost-row-unassigned")
  await expect(unassigned).toBeVisible()
  await expect(unassigned).toContainText("未分配")
  await expect(unassigned).toContainText("不计预算")
  await expect(page.getByTestId("cost-headcount-unassigned")).toHaveText("1")

  const total = page.getByTestId("cost-stats-total")
  await expect(total).toContainText("公司合计")
  await expect(page.getByTestId("cost-stats-total-headcount")).toHaveText("4")
  await expect(total).toContainText(money(seeded.companyBudget))

  await expect(page.getByTestId("cost-budget-note")).toContainText(
    "父预算覆盖整个子树",
  )
  await expect(page.getByTestId("cost-stats-amount-note")).toContainText(
    "已发是发放时点的扣减",
  )
})

test("drills into employees and deep-links to the payroll list", async ({
  page,
}) => {
  const seeded = await seedCostCompany()
  await setActiveCompany(page, seeded.companyId)
  await openCostStats(page)

  await page.getByTestId(`cost-drill-${seeded.rootCode}`).click()
  const drawer = page.getByTestId("cost-drill-down")
  await expect(drawer).toBeVisible()
  await expect(drawer.getByTestId("cost-drill-count")).toContainText("共 3 人")
  for (const employeeNo of seeded.employeeNos.slice(0, 3)) {
    await expect(
      drawer.getByTestId(`cost-drill-employee-${employeeNo}`),
    ).toBeVisible()
  }
  await expect(
    drawer.getByTestId(`cost-drill-employee-${seeded.employeeNos[3]}`),
  ).toHaveCount(0)
  await expect(drawer.getByTestId("cost-drill-headcount")).toContainText("3")

  await drawer.getByTestId("cost-drill-to-list").click()
  await expect(page).toHaveURL(/\/payroll\/results\?.*cost_org_id=/)
  await expect(page.getByTestId("results-workspace")).toBeVisible()
  await expect(page.getByTestId("results-count")).toContainText("共 3 人")
  await expect(page.getByLabel("成本中心筛选")).toContainText("生产成本中心")

  await openCostStats(page)
  await page.getByTestId("cost-drill-unassigned").click()
  const unassignedDrawer = page.getByTestId("cost-drill-down")
  await expect(unassignedDrawer).toBeVisible()
  await expect(unassignedDrawer.getByTestId("cost-drill-count")).toContainText(
    "共 1 人",
  )
  await expect(
    unassignedDrawer.getByTestId(
      `cost-drill-employee-${seeded.employeeNos[3]}`,
    ),
  ).toBeVisible()
  await unassignedDrawer.getByTestId("cost-drill-to-list").click()
  await expect(page).toHaveURL(/unassigned=true/)
  await expect(page.getByTestId("results-count")).toContainText("共 1 人")
  await expect(page.getByLabel("成本中心筛选")).toContainText("未分配")
})

test("a month without a successful run shows an empty table plus status", async ({
  page,
}) => {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await setActiveCompany(page, company.id)
  await openCostStats(page)

  await expect(page.getByTestId("cost-stats-no-run-status")).toContainText(
    "尚无成功核算批次",
  )
  await expect(page.getByTestId("cost-stats-no-run-status")).toContainText(
    "草稿",
  )
  await expect(page.getByTestId("cost-stats-empty-table")).toBeVisible()
  await expect(page.getByTestId("cost-stats-kpis")).toHaveCount(0)
  await expect(page.getByTestId("cost-stats-table")).toHaveCount(0)
})
