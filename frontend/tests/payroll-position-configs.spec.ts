import { expect, type Page, test } from "@playwright/test"

import {
  assemblePosition,
  createCalcScheme,
  createCompany,
  createComposition,
  createDepartment,
  createEmployee,
  createPosition,
  createWorkdayParam,
  resignEmployee,
} from "./utils/api"
import { setActiveCompany } from "./utils/company"
import {
  randomCalcSchemeCode,
  randomCompanyCode,
  randomCompanyName,
  randomCompositionCode,
  randomDepartmentCode,
  randomDepartmentName,
  randomEmployeeName,
  randomEmployeeNo,
  randomPositionCode,
  randomPositionName,
  randomWorkdayCode,
} from "./utils/random"

const POSITIONS_PATH = "/payroll/config/positions"

async function openWithFreshCompany(page: Page) {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await setActiveCompany(page, company.id)
  await page.goto(POSITIONS_PATH)
  return company
}

async function createCompanyFixtures() {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  const department = await createDepartment({
    company_id: company.id,
    dept_code: randomDepartmentCode(),
    dept_name: randomDepartmentName(),
  })
  const position = await createPosition({
    company_id: company.id,
    position_code: randomPositionCode(),
    position_name: randomPositionName(),
  })
  const composition = await createComposition({
    company_id: company.id,
    comp_code: randomCompositionCode(),
    comp_name: "标准薪资构成",
  })
  const scheme = await createCalcScheme({
    company_id: company.id,
    calc_code: randomCalcSchemeCode(),
    calc_name: "标准计算方案",
  })
  const workday = await createWorkdayParam({
    company_id: company.id,
    workday_code: randomWorkdayCode(),
    workday_name: "标准工作日参数",
  })
  return { company, department, position, composition, scheme, workday }
}

async function chooseSelect(page: Page, label: string, optionPattern: RegExp) {
  await page.getByRole("combobox", { name: label }).click()
  await page.getByRole("option", { name: optionPattern }).click()
}

test("empty state points to the positions page", async ({ page }) => {
  await openWithFreshCompany(page)

  await expect(page.getByTestId("empty-state")).toContainText("还没有岗位")
  await expect(page.getByRole("link", { name: "前往岗位页面" })).toBeVisible()
})

test("shows an error state and recovers on retry", async ({ page }) => {
  const { company, position } = await createCompanyFixtures()
  await setActiveCompany(page, company.id)
  let shouldFail = true
  await page.route(
    /\/api\/v1\/payroll\/position-configs\/\?/,
    async (route) => {
      if (shouldFail) {
        await route.fulfill({
          status: 500,
          contentType: "application/json",
          body: JSON.stringify({
            detail: { code: "internal_error", message: "服务器内部错误" },
          }),
        })
        return
      }
      await route.continue()
    },
  )

  await page.goto(POSITIONS_PATH)

  // React Query retries a few times before surfacing the shared error state.
  await expect(page.getByTestId("error-state")).toContainText(
    "服务器内部错误",
    { timeout: 20_000 },
  )
  shouldFail = false
  await page.getByRole("button", { name: "重试" }).click()
  await expect(page.getByTestId("position-config-table")).toContainText(
    position.position_code,
  )
})

test("assembles a position, previews employees, edits, and deletes the assembly", async ({
  page,
}) => {
  const { company, department, position, composition, scheme, workday } =
    await createCompanyFixtures()
  const firstEmployee = await createEmployee({
    employee_no: randomEmployeeNo(),
    name: randomEmployeeName(),
    dept_id: department.id,
    position_id: position.id,
  })
  const secondEmployee = await createEmployee({
    employee_no: randomEmployeeNo(),
    name: randomEmployeeName(),
    dept_id: department.id,
    position_id: position.id,
    status: "probation",
  })
  const resignedEmployee = await createEmployee({
    employee_no: randomEmployeeNo(),
    name: randomEmployeeName(),
    dept_id: department.id,
    position_id: position.id,
  })
  await resignEmployee(resignedEmployee.id)
  const secondWorkday = await createWorkdayParam({
    company_id: company.id,
    workday_code: randomWorkdayCode(),
    workday_name: "调整后工作日参数",
  })

  await setActiveCompany(page, company.id)
  await page.goto(POSITIONS_PATH)

  const actions = page.getByTestId(
    `position-config-actions-${position.position_code}`,
  )
  await expect(page.getByTestId("position-config-table")).toContainText(
    position.position_code,
  )
  await expect(
    page.getByTestId(`position-employee-count-${position.position_code}`),
  ).toHaveText("3")
  await expect(page.getByTestId("position-config-summary")).toContainText(
    "未装配",
  )
  await expect(page.getByTestId("position-unconfigured-count")).toHaveText("1")
  await expect(page.getByTestId("position-affected-employees")).toHaveText("3")

  await actions.getByRole("button", { name: "装配", exact: true }).click()
  await expect(
    page.getByRole("heading", {
      name: `装配岗位薪资 · ${position.position_name}`,
    }),
  ).toBeVisible()

  await chooseSelect(page, "薪资构成", new RegExp(composition.comp_code))
  await chooseSelect(page, "计算方案", new RegExp(scheme.calc_code))
  await chooseSelect(page, "工作日参数", new RegExp(workday.workday_code))
  await page.getByLabel("备注").fill("首装配")
  await page.getByLabel("修订说明").fill("初始化岗位薪资")

  const assembleRequest = page.waitForRequest(
    (request) =>
      request.method() === "PUT" &&
      request.url().endsWith(`/api/v1/payroll/position-configs/${position.id}`),
  )
  await page.getByRole("button", { name: "保存装配" }).click()
  const request = await assembleRequest
  expect(request.postDataJSON()).toMatchObject({
    comp_id: composition.id,
    calc_scheme_id: scheme.id,
    workday_param_id: workday.id,
    note: "首装配",
    base_revision_no: 0,
    change_note: "初始化岗位薪资",
  })

  await expect(page.getByTestId("position-config-table")).toContainText(
    "已装配",
  )
  await expect(
    page.getByTestId(`position-config-actions-${position.position_code}`),
  ).toBeVisible()
  await expect(page.getByTestId("position-config-table")).toContainText(
    composition.comp_code,
  )
  await expect(page.getByTestId("position-unconfigured-count")).toHaveText("0")
  await expect(page.getByTestId("position-affected-employees")).toHaveText("0")

  await actions.getByRole("button", { name: "展开员工", exact: true }).click()
  const preview = page.getByTestId("employee-preview-dialog")
  await expect(preview).toBeVisible()
  await expect(page.getByTestId("employee-preview-count")).toContainText("3")
  await expect(
    page.getByTestId(`employee-preview-row-${firstEmployee.employee_no}`),
  ).toBeVisible()
  await expect(
    page.getByTestId(`employee-preview-row-${secondEmployee.employee_no}`),
  ).toBeVisible()
  await expect(
    page.getByTestId(`employee-preview-row-${resignedEmployee.employee_no}`),
  ).toBeVisible()
  await page.keyboard.press("Escape")
  await expect(preview).toHaveCount(0)

  await actions.getByRole("button", { name: "编辑装配", exact: true }).click()
  await expect(
    page.getByRole("heading", {
      name: `编辑岗位薪资装配 · ${position.position_name}`,
    }),
  ).toBeVisible()
  await chooseSelect(page, "工作日参数", new RegExp(secondWorkday.workday_code))
  await page.getByLabel("修订说明").fill("调整工作日参数")
  await page.getByRole("button", { name: "保存装配" }).click()

  await expect(page.getByTestId("position-config-table")).toContainText("r2")
  await actions.getByRole("button", { name: "编辑装配", exact: true }).click()
  await expect(page.getByTestId("position-config-revision-2")).toBeVisible()
  await expect(page.getByTestId("position-config-revision-2")).toContainText(
    secondWorkday.workday_code,
  )
  await page.keyboard.press("Escape")

  await actions.getByRole("button", { name: "删除装配", exact: true }).click()
  const deleteDialog = page
    .getByRole("dialog")
    .filter({ hasText: "删除岗位薪资装配" })
  await expect(deleteDialog).toContainText(
    "历史薪资结果、归属快照与配置修订保持不变",
  )
  await deleteDialog.getByRole("button", { name: "删除装配" }).click()

  await expect(page.getByTestId("position-config-table")).toContainText(
    "未装配",
  )
  await expect(page.getByTestId("position-unconfigured-count")).toHaveText("1")
  await expect(page.getByTestId("position-affected-employees")).toHaveText("3")

  await actions.getByRole("button", { name: "装配", exact: true }).click()
  await expect(page.getByTestId("position-config-revision-2")).toBeVisible()
  await expect(page.getByTestId("position-config-revision-1")).toBeVisible()
})

test("filters the list by assembly and position state", async ({ page }) => {
  const { company, position, composition, scheme, workday } =
    await createCompanyFixtures()
  const unconfigured = await createPosition({
    company_id: company.id,
    position_code: randomPositionCode(),
    position_name: randomPositionName(),
  })
  const inactive = await createPosition({
    company_id: company.id,
    position_code: randomPositionCode(),
    position_name: randomPositionName(),
    is_active: false,
  })
  await assemblePosition({
    position_id: position.id,
    comp_id: composition.id,
    calc_scheme_id: scheme.id,
    workday_param_id: workday.id,
  })

  await setActiveCompany(page, company.id)
  await page.goto(POSITIONS_PATH)

  await expect(page.getByTestId("position-config-table")).toContainText(
    position.position_code,
  )
  await expect(page.getByTestId("position-config-table")).toContainText(
    unconfigured.position_code,
  )

  await page.getByRole("combobox", { name: "装配状态筛选" }).click()
  await page.getByRole("option", { name: "已装配", exact: true }).click()
  await expect(page.getByTestId("position-config-table")).toContainText(
    position.position_code,
  )
  await expect(page.getByTestId("position-config-table")).not.toContainText(
    unconfigured.position_code,
  )

  await page.getByRole("combobox", { name: "装配状态筛选" }).click()
  await page.getByRole("option", { name: "未装配", exact: true }).click()
  await expect(page.getByTestId("position-config-table")).toContainText(
    unconfigured.position_code,
  )
  await expect(page.getByTestId("position-config-table")).not.toContainText(
    position.position_code,
  )

  await page.getByRole("combobox", { name: "岗位状态筛选" }).click()
  await page.getByRole("option", { name: "停用岗位", exact: true }).click()
  await expect(page.getByTestId("position-config-table")).toContainText(
    inactive.position_code,
  )
  await expect(page.getByTestId("position-config-table")).not.toContainText(
    unconfigured.position_code,
  )

  await page.getByRole("combobox", { name: "岗位状态筛选" }).click()
  await page.getByRole("option", { name: "全部岗位状态", exact: true }).click()
  await expect(page.getByTestId("position-config-table")).toContainText(
    unconfigured.position_code,
  )

  await page.getByLabel("搜索岗位").fill(position.position_code)
  await expect(page.getByTestId("empty-state")).toContainText("没有匹配的岗位")
  await page.getByRole("button", { name: "清除筛选" }).click()
  await expect(page.getByTestId("position-config-table")).toContainText(
    position.position_code,
  )
})
