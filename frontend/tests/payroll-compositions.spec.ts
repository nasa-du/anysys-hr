import { expect, type Page, test } from "@playwright/test"

import { createCompany, createComposition } from "./utils/api"
import { setActiveCompany } from "./utils/company"
import { randomCompanyCode, randomCompanyName } from "./utils/random"

const COMPOSITIONS_PATH = "/payroll/config/compositions"

async function openWithFreshCompany(page: Page) {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await setActiveCompany(page, company.id)
  await page.goto(COMPOSITIONS_PATH)
  await expect(page.getByTestId("empty-state")).toContainText("还没有薪资构成")
  return company
}

async function openCreateDrawer(page: Page) {
  await page
    .getByRole("button", { name: "新建薪资构成", exact: true })
    .first()
    .click()
  await expect(
    page.getByRole("heading", { name: "新建薪资构成" }),
  ).toBeVisible()
}

test("creates a composition with version 1, the live total, and usage positions", async ({
  page,
}) => {
  await openWithFreshCompany(page)
  await openCreateDrawer(page)

  await page.getByLabel(/^编码/).fill("std")
  await expect(page.getByLabel(/^编码/)).toHaveValue("STD")
  await page.getByLabel(/^名称/).fill("标准薪资构成")
  await page.getByLabel("备注", { exact: true }).fill("初始版本")

  const amounts: Record<string, string> = {
    基本工资: "10000",
    高温补贴: "300",
    绩效工资: "2000",
    加班费标准: "1000",
    保密津贴: "500",
    社保补贴: "200",
    竞业补贴: "0",
  }
  for (const [label, value] of Object.entries(amounts)) {
    await page.getByLabel(label, { exact: true }).fill(value)
  }
  await expect(page.getByTestId("composition-live-total")).toContainText(
    "14,000.00",
  )

  const createRequest = page.waitForRequest(
    (request) =>
      request.method() === "POST" &&
      request.url().endsWith("/api/v1/payroll/compositions/"),
  )
  await page.getByRole("button", { name: "创建薪资构成" }).click()
  const request = await createRequest
  expect(request.postDataJSON()).toMatchObject({
    comp_code: "STD",
    comp_name: "标准薪资构成",
    total_package: "14000.00",
  })

  await expect(page.getByTestId("composition-table")).toBeVisible()
  await expect(
    page.getByTestId("composition-table").getByText("STD", { exact: true }),
  ).toBeVisible()
  await expect(page.getByTestId("composition-amount-base_salary")).toHaveText(
    "10,000.00",
  )
  await expect(page.getByTestId("composition-total-package")).toHaveText(
    "14,000.00",
  )
  await expect(page.getByTestId("composition-total-check")).toContainText(
    "强校验通过",
  )
  await expect(page.getByTestId("composition-version-1")).toBeVisible()
  await expect(page.getByTestId("composition-positions")).toContainText(
    "暂无岗位引用",
  )
})

test("performance can be entered as the target total minus the other six", async ({
  page,
}) => {
  await openWithFreshCompany(page)
  await openCreateDrawer(page)

  await page.getByLabel("基本工资", { exact: true }).fill("10000")
  await page.getByLabel("高温补贴", { exact: true }).fill("300")
  await page.getByLabel("加班费标准", { exact: true }).fill("1000")
  await page.getByLabel("保密津贴", { exact: true }).fill("500")
  await page.getByLabel("社保补贴", { exact: true }).fill("200")
  await page.getByLabel("竞业补贴", { exact: true }).fill("0")

  await page.getByRole("switch", { name: "按合计倒算绩效" }).click()
  await page.getByLabel("目标合计").fill("15000")

  await expect(page.getByLabel("绩效工资", { exact: true })).toHaveValue(
    "3000.00",
  )
  await expect(page.getByTestId("composition-live-total")).toContainText(
    "15,000.00",
  )
})

test("a new version appends immutable history and becomes current", async ({
  page,
}) => {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await createComposition({
    company_id: company.id,
    comp_code: "STD",
    comp_name: "标准薪资构成",
  })
  await setActiveCompany(page, company.id)
  await page.goto(COMPOSITIONS_PATH)

  await expect(page.getByTestId("composition-version-1")).toBeVisible()
  await page
    .getByTestId("composition-detail")
    .getByRole("button", { name: "新建版本" })
    .click()
  await expect(page.getByRole("heading", { name: /新建版本/ })).toBeVisible()

  await page.getByLabel("基本工资", { exact: true }).fill("11000")
  await expect(page.getByTestId("composition-live-total")).toContainText(
    "15,000.00",
  )
  await page.getByLabel("版本备注").fill("年度调薪")
  await page.getByRole("button", { name: "创建版本" }).click()

  await expect(page.getByTestId("composition-version-2")).toBeVisible()
  await expect(page.getByTestId("composition-version-2")).toContainText("当前")
  await expect(page.getByTestId("composition-version-2")).toContainText(
    "年度调薪",
  )
  await expect(page.getByTestId("composition-version-1")).toContainText("历史")
  await expect(page.getByTestId("composition-total-package")).toHaveText(
    "15,000.00",
  )
  await expect(
    page.getByTestId("composition-table").getByText("v2", { exact: true }),
  ).toBeVisible()
})

test("duplicate codes show the server field error without leaving the drawer", async ({
  page,
}) => {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await createComposition({
    company_id: company.id,
    comp_code: "STD",
    comp_name: "标准薪资构成",
  })
  await setActiveCompany(page, company.id)
  await page.goto(COMPOSITIONS_PATH)
  await openCreateDrawer(page)

  await page.getByLabel(/^编码/).fill("STD")
  await page.getByLabel(/^名称/).fill("重复构成")
  await page.getByRole("button", { name: "创建薪资构成" }).click()

  await expect(page.getByText("薪资构成编码已存在")).toBeVisible()
  await expect(
    page.getByRole("heading", { name: "新建薪资构成" }),
  ).toBeVisible()
})

test("metadata edits update identity and deactivate an unreferenced composition", async ({
  page,
}) => {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await createComposition({
    company_id: company.id,
    comp_code: "STD",
    comp_name: "标准薪资构成",
  })
  await setActiveCompany(page, company.id)
  await page.goto(COMPOSITIONS_PATH)

  await page
    .getByTestId("composition-detail")
    .getByRole("button", { name: "编辑信息" })
    .click()
  await expect(
    page.getByRole("heading", { name: "编辑薪资构成信息" }),
  ).toBeVisible()

  await page.getByLabel(/^名称/).fill("标准薪资构成（改）")
  await page.getByTestId("composition-active-switch").click()
  await page.getByRole("button", { name: "保存", exact: true }).click()

  const detail = page.getByTestId("composition-detail")
  await expect(detail).toContainText("标准薪资构成（改）")
  await expect(detail.getByText("停用", { exact: true })).toBeVisible()
  await expect(page.getByTestId("composition-version-1")).toBeVisible()
})

test("shows position usage from the composition list contract", async ({
  page,
}) => {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await setActiveCompany(page, company.id)
  const compositionId = "01900000-0000-7000-8000-000000000066"
  const now = new Date().toISOString()
  const fixture = {
    id: compositionId,
    company_id: company.id,
    comp_code: "STD",
    comp_name: "标准薪资构成",
    is_active: true,
    note: null,
    created_at: now,
    updated_at: now,
    revision_no: 1,
    version_count: 1,
    position_count: 1,
    positions: [
      {
        id: "01900000-0000-7000-8000-000000000077",
        position_code: "POS-OP",
        position_name: "操作工",
        is_active: true,
      },
    ],
    current_version: {
      id: "01900000-0000-7000-8000-000000000088",
      comp_id: compositionId,
      version_no: 1,
      base_salary: "10000.00",
      hightemp_subsidy: "300.00",
      performance_salary: "2000.00",
      overtime_pay: "1000.00",
      confidentiality_allowance: "500.00",
      social_subsidy: "200.00",
      noncompete_subsidy: "0.00",
      total_package: "14000.00",
      change_note: null,
      created_by: null,
      created_by_name: "管理员",
      created_at: now,
    },
  }

  await page.route(/\/api\/v1\/payroll\/compositions\/\?/, (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ data: [fixture], count: 1 }),
    }),
  )
  await page.route(
    new RegExp(`/api/v1/payroll/compositions/${compositionId}/versions/`),
    (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          data: [fixture.current_version],
          count: 1,
        }),
      }),
  )

  await page.goto(COMPOSITIONS_PATH)

  await expect(page.getByTestId("composition-table")).toContainText("POS-OP")
  await expect(page.getByTestId("composition-positions")).toContainText(
    "操作工",
  )
})
