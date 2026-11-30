import { expect, type Page, type Route, test } from "@playwright/test"

import {
  confirmPayrollMonth,
  createCompany,
  payPayrollMonth,
  unconfirmPayrollMonth,
  unlockPayrollMonth,
  updatePayrollInput,
} from "./utils/api"
import { setActiveCompany } from "./utils/company"
import { PAYROLL_MONTH, seedPayrollCompany } from "./utils/payroll"
import { randomCompanyCode, randomCompanyName } from "./utils/random"

const REQUEST_DELAY_MS = 1_500
const SLOW_REQUEST_TIMEOUT_MS = 20_000

function failWithInternalError(route: Route) {
  return route.fulfill({
    status: 500,
    contentType: "application/json",
    body: JSON.stringify({
      detail: { code: "internal_error", message: "服务器内部错误" },
    }),
  })
}

async function createActiveCompany(page: Page) {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await setActiveCompany(page, company.id)
  return company
}

test("payroll pages show the shared loading state while companies load", async ({
  page,
}) => {
  await createActiveCompany(page)
  await page.route(/\/api\/v1\/companies\/\?/, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, REQUEST_DELAY_MS))
    await route.continue()
  })

  await page.goto("/payroll/results")

  await expect(
    page.getByRole("heading", { name: "工资列表", exact: true }),
  ).toBeVisible()
  await expect(page.getByTestId("loading-state")).toBeVisible()
  await expect(page.getByTestId("loading-state")).toHaveCount(0, {
    timeout: SLOW_REQUEST_TIMEOUT_MS,
  })
})

test("a fresh company sees the payroll empty states without month context on configuration pages", async ({
  page,
}) => {
  await createActiveCompany(page)

  await page.goto("/payroll/results")
  await expect(page.getByTestId("payroll-month-bar")).toBeVisible()
  await expect(page.getByTestId("results-no-run")).toContainText("尚无记录")
  await expect(page.getByTestId("empty-state")).toContainText(
    "还没有可展示的薪资结果",
  )

  await page.goto("/payroll/config/compositions")
  await expect(page.getByTestId("empty-state")).toContainText("还没有薪资构成")
  await expect(page.getByTestId("payroll-month-bar")).toHaveCount(0)
})

test("a failed company list shows the shared error state and recovers on retry", async ({
  page,
}) => {
  await createActiveCompany(page)
  await page.route(/\/api\/v1\/companies\/\?/, failWithInternalError)

  await page.goto("/payroll/results")
  await expect(page.getByTestId("error-state")).toBeVisible({
    timeout: SLOW_REQUEST_TIMEOUT_MS,
  })

  await page.unroute(/\/api\/v1\/companies\/\?/)
  await page.getByRole("button", { name: "重试" }).click()

  await expect(page.getByTestId("error-state")).toHaveCount(0)
  await expect(
    page.getByRole("heading", { name: "工资列表", exact: true }),
  ).toBeVisible()
})

test("the payroll month bar stacks within a narrow viewport", async ({
  page,
}) => {
  await createActiveCompany(page)
  await page.setViewportSize({ width: 390, height: 844 })

  await page.goto("/payroll/results")

  await expect(page.getByTestId("payroll-month-bar")).toBeVisible()
  await expect(page.getByLabel("薪资月份")).toBeVisible()
  for (const action of ["导入", "重算", "确认", "发工资条", "解锁"]) {
    await expect(
      page.getByRole("button", { name: action, exact: true }),
    ).toBeVisible()
  }

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(1)
})

test("a paid month shows the frozen snapshot and unlocking marks it stale", async ({
  page,
}) => {
  const seeded = await seedPayrollCompany()
  await confirmPayrollMonth(seeded.companyId, PAYROLL_MONTH)
  await payPayrollMonth(seeded.companyId, PAYROLL_MONTH)
  await setActiveCompany(page, seeded.companyId)

  await page.goto(`/payroll/results?month=${PAYROLL_MONTH}`)
  await expect(page.getByTestId("payroll-status-badge")).toHaveText("已发放")
  await expect(page.getByTestId("results-notice-snapshot")).toContainText(
    "已发快照",
  )

  await unlockPayrollMonth(seeded.companyId, PAYROLL_MONTH, "状态测试：解锁")
  await unconfirmPayrollMonth(seeded.companyId, PAYROLL_MONTH)
  await updatePayrollInput(seeded.companyId, PAYROLL_MONTH, seeded.employeeId, [
    { field_key: "phone_allowance", value: "150.00" },
  ])

  await page.reload()
  await expect(page.getByTestId("results-notice-unlocked")).toContainText(
    "已发快照",
  )
  await expect(page.getByTestId("results-notice-needs-recalc")).toBeVisible()
})

test("the dark theme renders payroll content", async ({ page }) => {
  await createActiveCompany(page)
  await page.goto("/payroll/results")
  await page.getByTestId("theme-button").click()
  await page.getByTestId("dark-mode").click()

  await expect(page.locator("html")).toHaveClass(/dark/)
  await expect(page.getByTestId("payroll-month-bar")).toBeVisible()
  await expect(
    page.getByRole("heading", { name: "工资列表", exact: true }),
  ).toBeVisible()
})
