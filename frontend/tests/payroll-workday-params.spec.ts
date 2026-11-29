import { expect, type Page, test } from "@playwright/test"

import { createCompany } from "./utils/api"
import { setActiveCompany } from "./utils/company"
import { randomCompanyCode, randomCompanyName } from "./utils/random"

const WORKDAY_PATH = "/payroll/config/workday-params"

async function openWithFreshCompany(page: Page) {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await setActiveCompany(page, company.id)
  await page.goto(WORKDAY_PATH)
  await expect(page.getByTestId("empty-state")).toContainText(
    "还没有工作日参数",
  )
  return company
}

async function openCreateDrawer(page: Page) {
  await page
    .getByRole("button", { name: "新建工作日参数", exact: true })
    .first()
    .click()
  await expect(
    page.getByRole("heading", { name: "新建工作日参数集" }),
  ).toBeVisible()
}

test("creates a workday parameter set, edits values, and shows revisions", async ({
  page,
}) => {
  await openWithFreshCompany(page)
  await openCreateDrawer(page)

  await page.getByLabel(/^编码/).fill("std")
  await expect(page.getByLabel(/^编码/)).toHaveValue("STD")
  await page.getByLabel(/^名称/).fill("标准工时")
  await page.getByTestId("workday-field-avg_pay_days").fill("21.75")
  await page.getByTestId("workday-field-work_hours").fill("8")
  await page.getByTestId("workday-field-ot_mult_weekday").fill("1.5")
  await page.getByTestId("workday-field-ot_mult_weekend").fill("2")
  await page.getByTestId("workday-field-ot_mult_holiday").fill("3")
  await page.getByTestId("workday-field-min_wage").fill("2100")
  await page.getByLabel("最低工资说明").fill("上海 2026 年执行")
  await page.getByLabel("备注").fill("初始参数")

  const createRequest = page.waitForRequest(
    (request) =>
      request.method() === "POST" &&
      request.url().endsWith("/api/v1/payroll/workday-params/"),
  )
  await page.getByRole("button", { name: "创建工作日参数" }).click()
  const request = await createRequest
  expect(request.postDataJSON()).toMatchObject({
    workday_code: "STD",
    workday_name: "标准工时",
    avg_pay_days: "21.75",
    work_hours: "8",
    min_wage: "2100",
    min_wage_note: "上海 2026 年执行",
  })

  await expect(page.getByTestId("workday-param-table")).toContainText("STD")
  await expect(page.getByTestId("workday-param-detail")).toContainText(
    "标准工时",
  )
  await expect(page.getByTestId("workday-value-avg_pay_days")).toHaveText(
    "21.75",
  )
  await expect(page.getByTestId("workday-value-work_hours")).toHaveText("8")
  await expect(page.getByTestId("workday-value-min_wage")).toHaveText(
    "2,100.00",
  )
  await expect(page.getByTestId("workday-positions")).toContainText(
    "暂无岗位引用",
  )
  await expect(page.getByTestId("workday-revision-1")).toBeVisible()
  await expect(page.getByTestId("workday-revision-1")).toContainText(
    "计薪 21.75 天",
  )

  await page.getByRole("button", { name: "编辑参数" }).click()
  await expect(
    page.getByRole("heading", { name: "编辑工作日参数 · 标准工时" }),
  ).toBeVisible()
  await page.getByTestId("workday-field-work_hours").fill("7.5")
  await page.getByLabel("修订说明").fill("年度调整")
  await page.getByRole("button", { name: "保存", exact: true }).click()

  await expect(page.getByTestId("workday-value-work_hours")).toHaveText("7.5")
  await expect(page.getByTestId("workday-revision-2")).toBeVisible()
  await expect(page.getByTestId("workday-revision-2")).toContainText("年度调整")
})

test("rejects values that break the pricing rules", async ({ page }) => {
  await openWithFreshCompany(page)
  await openCreateDrawer(page)

  await page.getByLabel(/^编码/).fill("BAD")
  await page.getByLabel(/^名称/).fill("非法工时")
  await page.getByTestId("workday-field-work_hours").fill("0")
  await page.getByTestId("workday-field-ot_mult_weekday").fill("0.5")
  await page.getByRole("button", { name: "创建工作日参数" }).click()

  await expect(page.getByText("日工作小时必须大于 0")).toBeVisible()
  await expect(page.getByText("工作日加班倍数不能小于 1")).toBeVisible()
  await expect(
    page.getByRole("heading", { name: "新建工作日参数集" }),
  ).toBeVisible()
  await expect(page.getByTestId("workday-param-table")).toHaveCount(0)
})
