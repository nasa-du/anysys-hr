import { expect, type Page, test } from "@playwright/test"

import { setActiveCompany, switchCompany } from "./utils/company"
import { PAYROLL_MONTH as MONTH, seedPayrollCompany } from "./utils/payroll"

async function openResults(page: Page) {
  await page.goto(`/payroll/results?month=${MONTH}`)
  await expect(
    page.getByRole("heading", { name: "工资列表", exact: true }),
  ).toBeVisible()
  await expect(page.getByTestId("results-workspace")).toBeVisible()
}

test("two companies' payroll results stay invisible across the company switch", async ({
  page,
}) => {
  const first = await seedPayrollCompany()
  const second = await seedPayrollCompany()
  await setActiveCompany(page, first.companyId)

  await openResults(page)
  await expect(page.getByTestId(`result-row-${first.employeeNo}`)).toBeVisible()
  await expect(page.getByTestId(`result-row-${second.employeeNo}`)).toHaveCount(
    0,
  )
  await expect(page.getByTestId("results-count")).toContainText("共 1 人")

  await switchCompany(page, second.companyName)
  await expect(page.getByTestId("payroll-month-bar")).toBeVisible()
  await expect(
    page.getByTestId(`result-row-${second.employeeNo}`),
  ).toBeVisible()
  await expect(page.getByTestId(`result-row-${first.employeeNo}`)).toHaveCount(
    0,
  )
  await expect(page.getByTestId("results-count")).toContainText("共 1 人")

  await switchCompany(page, first.companyName)
  await expect(page.getByTestId(`result-row-${first.employeeNo}`)).toBeVisible()
  await expect(page.getByTestId(`result-row-${second.employeeNo}`)).toHaveCount(
    0,
  )
})

test("a company switch clears payroll filters and configuration context", async ({
  page,
}) => {
  const first = await seedPayrollCompany()
  const second = await seedPayrollCompany()
  await setActiveCompany(page, first.companyId)

  await openResults(page)
  await page.getByLabel("搜索工号或姓名").fill(first.employeeNo)
  await expect(page.getByTestId("results-count")).toContainText("共 1 人")
  await expect(page.getByTestId(`result-row-${first.employeeNo}`)).toBeVisible()

  await switchCompany(page, second.companyName)
  await expect(page.getByLabel("搜索工号或姓名")).toHaveValue("")
  await expect(
    page.getByTestId(`result-row-${second.employeeNo}`),
  ).toBeVisible()
  await expect(page.getByTestId(`result-row-${first.employeeNo}`)).toHaveCount(
    0,
  )
  await expect(page.getByTestId("results-count")).toContainText("共 1 人")

  // Navigate through the SPA: a full page load would re-run the init script
  // that pins the first company.
  await page.getByRole("link", { name: "薪资构成", exact: true }).click()
  await expect(
    page.getByRole("heading", { name: "薪资构成", exact: true }),
  ).toBeVisible()
  await expect(page.getByTestId("composition-table")).toContainText(
    second.compCode,
  )
  await expect(page.getByTestId("composition-table")).not.toContainText(
    first.compCode,
  )

  await page.getByRole("link", { name: "计算方案", exact: true }).click()
  await expect(
    page.getByRole("heading", { name: "计算方案", exact: true }),
  ).toBeVisible()
  const schemeTable = page.getByTestId("calc-scheme-table")
  await expect(schemeTable).toContainText(second.calcCode)
  await expect(schemeTable).not.toContainText(first.calcCode)
})
