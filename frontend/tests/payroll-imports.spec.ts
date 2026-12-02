import { readFile } from "node:fs/promises"

import { expect, type Page, test } from "@playwright/test"

import {
  createCompany,
  createDepartment,
  createEmployee,
  createPosition,
} from "./utils/api"
import { setActiveCompany } from "./utils/company"
import {
  randomCompanyCode,
  randomCompanyName,
  randomDepartmentCode,
  randomEmployeeName,
  randomEmployeeNo,
  randomPositionCode,
} from "./utils/random"

const MONTH = "2026-09"

async function seedCompany(page: Page, employeeCount = 2) {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  const department = await createDepartment({
    company_id: company.id,
    dept_code: randomDepartmentCode(),
    dept_name: "导入测试部",
  })
  const position = await createPosition({
    company_id: company.id,
    position_code: randomPositionCode(),
    position_name: "导入测试岗",
  })
  const employees = []
  for (let index = 0; index < employeeCount; index += 1) {
    employees.push(
      await createEmployee({
        employee_no: randomEmployeeNo(),
        name: randomEmployeeName(),
        dept_id: department.id,
        position_id: position.id,
        hire_date: "2025-01-01",
      }),
    )
  }
  await setActiveCompany(page, company.id)
  return { company, department, position, employees }
}

async function openImports(page: Page, month = MONTH) {
  await page.goto(`/payroll/imports?month=${month}`)
  await expect(
    page.getByRole("heading", { name: "月度导入", exact: true }),
  ).toBeVisible()
  await expect(page.getByTestId("imports-workspace")).toBeVisible()
}

async function previewPaste(page: Page, text: string) {
  await page.getByRole("button", { name: "新建导入", exact: true }).click()
  const wizard = page.getByTestId("import-wizard")
  await expect(wizard).toBeVisible()
  await wizard.getByRole("button", { name: "粘贴内容", exact: true }).click()
  await wizard.getByLabel("粘贴导入内容").fill(text)
  await wizard.getByRole("button", { name: "下一步 · 列映射" }).click()
  await expect(page.getByTestId("import-mapping-step")).toBeVisible()
  await page.getByRole("button", { name: "下一步 · 预览校验" }).click()
  await expect(page.getByTestId("import-preview-step")).toBeVisible()
}

test("下载模板 downloads the backend-generated blank xlsx", async ({
  page,
}) => {
  await seedCompany(page, 1)
  await openImports(page)

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "下载模板", exact: true }).click(),
  ])

  expect(download.suggestedFilename()).toBe("薪资月度输入模板-空白.xlsx")
  const downloadPath = await download.path()
  expect(downloadPath).not.toBeNull()
  const content = await readFile(downloadPath as string)
  expect(content.length).toBeGreaterThan(0)
  expect(content.subarray(0, 2).toString()).toBe("PK")
})

test("the import wizard previews and commits payroll-owned columns", async ({
  page,
}) => {
  const { employees } = await seedCompany(page)
  const [first, second] = employees
  await openImports(page)
  await expect(page.getByTestId("import-attendance-card")).toContainText(
    "缺月考勤",
  )
  await expect(page.getByTestId("import-input-card")).toContainText(
    "输入版本 v0",
  )

  await previewPaste(
    page,
    [
      "工号,姓名,话费,车补,其他,生产奖,提成,行政扣减,本期社保,本期个税,已发,工作日出勤,备注",
      `${first.employee_no},${first.name},100,300,0,300,0,0,-735,-180,0,20,x`,
      `${second.employee_no},${second.name},100,200,0,0,0,0,-892.5,-255,0,20,x`,
    ].join("\n"),
  )

  await expect(page.getByTestId("import-can-commit")).toContainText("可以提交")
  const ignored = page.getByTestId("ignored-columns")
  await expect(ignored).toContainText("工作日出勤")
  await expect(ignored).toContainText("备注")
  await expect(page.getByTestId("import-samples")).toContainText(
    first.employee_no,
  )
  await page.getByRole("button", { name: "提交导入" }).click()

  await expect(page.getByTestId("import-input-card")).toContainText(
    "输入版本 v1",
  )
  const history = page.getByTestId("batch-history")
  await expect(history).toContainText("已生效")
  await expect(history).toContainText("粘贴内容")

  await history.getByRole("button", { name: "查看" }).first().click()
  const detail = page.getByTestId("batch-detail-dialog")
  await expect(detail).toBeVisible()
  await expect(detail).toContainText("列映射")
  await expect(detail).toContainText(first.employee_no)
  await page.keyboard.press("Escape")
  await expect(detail).toHaveCount(0)
})

test("the manual-input drawer saves and clears a value with version bumps", async ({
  page,
}) => {
  const { employees } = await seedCompany(page, 1)
  const employee = employees[0]
  await openImports(page)

  await page.getByRole("button", { name: "逐人手工录入" }).click()
  const drawer = page.getByTestId("manual-input-list")
  await expect(drawer).toBeVisible()
  await page.getByLabel("搜索员工").fill(employee.employee_no)
  const row = page.getByTestId(`input-row-${employee.employee_no}`)
  await expect(row).toContainText(employee.name)
  await row.getByRole("button", { name: "编辑" }).click()

  const form = page.getByTestId("manual-input-form")
  await expect(form).toBeVisible()
  await expect(form).toContainText("输入版本 v0")
  await form.getByLabel("话费").fill("100")
  await page.getByTestId("manual-input-save").click()
  await expect(page.getByText(/输入版本升至 v1/)).toBeVisible()
  await expect(form).toContainText("输入版本 v1")
  await expect(form.getByLabel("话费")).toHaveValue("100.00")

  await form.getByLabel("话费").fill("")
  await page.getByTestId("manual-input-save").click()
  await expect(page.getByText(/输入版本升至 v2/)).toBeVisible()
  await expect(form).toContainText("输入版本 v2")
  await expect(form.getByLabel("话费")).toHaveValue("0.00")

  await form.getByRole("button", { name: "返回列表" }).click()
  await expect(page.getByTestId("manual-input-list")).toContainText(
    "输入版本 v2",
  )
})

test("preview reports unknown, duplicate, and out-of-employment rows", async ({
  page,
}) => {
  const { employees, department, position } = await seedCompany(page, 1)
  const employee = employees[0]
  const future = await createEmployee({
    employee_no: randomEmployeeNo(),
    name: randomEmployeeName(),
    dept_id: department.id,
    position_id: position.id,
    hire_date: "2026-09-15",
  })
  await openImports(page, "2026-08")
  await previewPaste(
    page,
    [
      "工号,话费",
      `${employee.employee_no},100`,
      `${employee.employee_no},200`,
      `${future.employee_no},100`,
      "E999999,100",
    ].join("\n"),
  )

  const issues = page.getByTestId("import-issues")
  await expect(issues).toContainText("duplicate_employee_no")
  await expect(issues).toContainText("unknown_employee")
  await expect(issues).toContainText("out_of_employment")
  const samples = page.getByTestId("import-samples")
  await expect(samples).toContainText("E999999")
  await expect(page.getByTestId("import-can-commit")).toContainText("不能提交")
  await expect(page.getByRole("button", { name: "提交导入" })).toBeDisabled()
})

test("the imports page stacks without horizontal overflow on a narrow viewport", async ({
  page,
}) => {
  await seedCompany(page, 1)
  await page.setViewportSize({ width: 390, height: 844 })
  await openImports(page)

  await expect(page.getByTestId("import-attendance-card")).toBeVisible()
  await expect(page.getByTestId("batch-history")).toBeVisible()
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(1)
})

test("the mapping step can ignore and reassign detected columns", async ({
  page,
}) => {
  const { employees } = await seedCompany(page, 1)
  const employee = employees[0]
  await openImports(page)
  await page.getByRole("button", { name: "新建导入", exact: true }).click()
  const wizard = page.getByTestId("import-wizard")
  await wizard.getByRole("button", { name: "粘贴内容", exact: true }).click()
  await wizard
    .getByLabel("粘贴导入内容")
    .fill(["工号,话费,车补", `${employee.employee_no},100,300`].join("\n"))
  await wizard.getByRole("button", { name: "下一步 · 列映射" }).click()
  await expect(page.getByTestId("import-mapping-step")).toBeVisible()

  const phoneSelect = page.getByLabel("映射列 话费")
  await phoneSelect.click()
  await page.getByRole("option", { name: "忽略此列" }).click()
  const carSelect = page.getByLabel("映射列 车补")
  await carSelect.click()
  await page.getByRole("option", { name: "话费", exact: true }).click()
  await page.getByRole("button", { name: "下一步 · 预览校验" }).click()

  await expect(page.getByTestId("import-preview-step")).toBeVisible()
  await expect(page.getByTestId("ignored-columns")).toContainText("话费")
  const sampleRow = page
    .getByTestId("import-samples")
    .locator("tbody tr")
    .first()
  await expect(sampleRow).toContainText("300.00")
  await expect(sampleRow).not.toContainText("100.00")
})

test("preview colors manual overwrites and a commit supersedes the prior batch", async ({
  page,
}) => {
  const { employees } = await seedCompany(page, 1)
  const employee = employees[0]
  await openImports(page)

  await page.getByRole("button", { name: "逐人手工录入" }).click()
  await page.getByLabel("搜索员工").fill(employee.employee_no)
  const row = page.getByTestId(`input-row-${employee.employee_no}`)
  await row.getByRole("button", { name: "编辑" }).click()
  const form = page.getByTestId("manual-input-form")
  await form.getByLabel("话费").fill("50")
  await page.getByTestId("manual-input-save").click()
  await expect(page.getByText(/输入版本升至 v1/)).toBeVisible()
  await page.keyboard.press("Escape")
  await expect(form).toHaveCount(0)

  await previewPaste(
    page,
    ["工号,话费", `${employee.employee_no},100`].join("\n"),
  )
  await expect(
    page
      .getByTestId("import-samples")
      .locator('[data-source="manual"]')
      .first(),
  ).toContainText("100.00")
  await expect(page.getByTestId("import-impact")).toContainText("50.00")
  await expect(page.getByTestId("import-source-legend")).toContainText(
    "覆盖手工值",
  )
  await page.getByRole("button", { name: "提交导入" }).click()
  await expect(page.getByTestId("import-input-card")).toContainText(
    "输入版本 v2",
  )

  await previewPaste(
    page,
    ["工号,话费", `${employee.employee_no},200`].join("\n"),
  )
  await page.getByRole("button", { name: "提交导入" }).click()
  await expect(page.getByTestId("import-input-card")).toContainText(
    "输入版本 v3",
  )

  const history = page.getByTestId("batch-history")
  await expect(history).toContainText("已替代")
  await expect(history).toContainText("已生效")
})

test("preview marks missing in-scope employees as zeroed", async ({ page }) => {
  const { employees } = await seedCompany(page, 2)
  const [present, missing] = employees
  await openImports(page)
  await previewPaste(
    page,
    ["工号,话费", `${present.employee_no},100`].join("\n"),
  )

  const zeroed = page.getByTestId("zeroed-samples")
  await expect(zeroed).toBeVisible()
  await expect(zeroed).toContainText(missing.employee_no)
  await expect(zeroed.locator('[data-source="zeroed"]').first()).toBeVisible()
  await expect(page.getByTestId("import-source-legend")).toContainText(
    "缺失将清零",
  )
})

test("the wizard uploads a CSV file through the shared parser", async ({
  page,
}) => {
  const { employees } = await seedCompany(page, 1)
  const employee = employees[0]
  await openImports(page)

  await page.getByRole("button", { name: "新建导入", exact: true }).click()
  const wizard = page.getByTestId("import-wizard")
  await wizard.getByLabel("选择导入文件").setInputFiles({
    name: "payroll-import.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(
      ["工号,话费,本期社保", `${employee.employee_no},100,-735`].join("\n"),
    ),
  })
  await expect(wizard.getByTestId("selected-file")).toContainText(
    "payroll-import.csv",
  )
  await wizard.getByRole("button", { name: "下一步 · 列映射" }).click()
  await expect(page.getByTestId("import-mapping-step")).toBeVisible()
})
