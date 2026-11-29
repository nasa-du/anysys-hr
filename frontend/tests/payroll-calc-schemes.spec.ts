import { expect, type Page, test } from "@playwright/test"

import { createCompany, ensureSystemFieldDefault } from "./utils/api"
import { setActiveCompany } from "./utils/company"
import { randomCompanyCode, randomCompanyName } from "./utils/random"

const SCHEMES_PATH = "/payroll/config/calc-schemes"

const uniqueSuffix = () => Math.random().toString(36).slice(2, 6).toUpperCase()

async function openWithFreshCompany(page: Page) {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await ensureSystemFieldDefault("net", "ROUND(gross + deduct_sum, 2)")
  await setActiveCompany(page, company.id)
  await page.goto(SCHEMES_PATH)
  return company
}

async function createScheme(page: Page) {
  const suffix = uniqueSuffix()
  const code = `STD${suffix}`
  const name = `标准计算方案 ${suffix}`
  await page.getByTestId("scheme-create-button").click()
  await expect(
    page.getByRole("heading", { name: "新增计算方案" }),
  ).toBeVisible()
  await page.getByLabel(/^方案编码/).fill(code)
  await page.getByLabel(/^方案名称/).fill(name)
  await page.getByTestId("scheme-create-submit").click()
  await expect(page.getByTestId("calc-scheme-table")).toContainText(code)
  await expect(page.getByTestId("calc-scheme-detail")).toContainText(name)
  await expect(page.locator('[data-slot="sheet-content"]')).toHaveCount(0)
  return { code, name }
}

test("creates a scheme, shows effective defaults, overrides a formula, and restores it", async ({
  page,
}) => {
  await openWithFreshCompany(page)
  const { code, name } = await createScheme(page)

  await expect(page.getByTestId("calc-scheme-detail")).toContainText(code)
  await expect(page.getByTestId("calc-scheme-detail")).toContainText(name)

  const netRow = page.getByTestId("scheme-formula-row-net")
  await expect(netRow).toContainText("默认")
  await expect(netRow).toContainText("ROUND(gross + deduct_sum, 2)")
  await expect(page.getByTestId("scheme-revision-1")).toBeVisible()
  await expect(page.getByTestId("consistency-checks")).toBeVisible()

  await page.getByTestId("scheme-formula-edit-net").click()
  const editor = page.getByTestId("scheme-formula-editor-input")
  await expect(editor).toHaveValue(/应发工资/)
  await expect(editor).toHaveValue(/扣减项小计/)

  await editor.fill("应发工资 + 100")
  await expect(page.getByTestId("scheme-formula-editor-ascii")).toContainText(
    "gross + 100",
  )
  await expect(
    page.getByTestId("scheme-formula-editor-dependencies"),
  ).toContainText("gross")

  const saveRequest = page.waitForRequest(
    (request) =>
      request.method() === "PUT" && request.url().endsWith("/formulas/"),
  )
  await page.getByTestId("scheme-formula-save").click()
  const request = await saveRequest
  expect(request.postDataJSON()).toMatchObject({
    formulas: [{ field_key: "net", formula: "gross + 100" }],
  })

  await expect(netRow).toContainText("覆盖")
  await expect(netRow).toContainText("gross + 100")
  await expect(page.getByTestId("scheme-revision-2")).toBeVisible()
  await expect(page.getByTestId("scheme-revision-2")).toContainText(
    "gross + 100",
  )

  await page.getByTestId("scheme-trial-button").click()
  await expect(page.getByTestId("scheme-trial-panel")).toContainText("合成样例")
  await expect(page.getByTestId("scheme-trial-panel")).toContainText("6600.00")

  await page.getByTestId("scheme-formula-edit-net").click()
  await page.getByTestId("scheme-formula-editor-restore").click()
  await expect(editor).toHaveValue(/应发工资 \+ 扣减项小计/)
  await page.getByTestId("scheme-formula-save").click()

  await expect(netRow).toContainText("默认")
  await expect(page.getByTestId("scheme-revision-3")).toBeVisible()
  await expect(netRow).not.toContainText("gross + 100")
})

test("rejects an invalid override and keeps the saved formulas", async ({
  page,
}) => {
  await openWithFreshCompany(page)
  await createScheme(page)

  await page.getByTestId("scheme-formula-edit-gross").click()
  const editor = page.getByTestId("scheme-formula-editor-input")
  await editor.fill("正常出勤工资 +")

  const saveRequest = page.waitForRequest(
    (request) =>
      request.method() === "PUT" && request.url().endsWith("/formulas/"),
  )
  await page.getByTestId("scheme-formula-save").click()
  const request = await saveRequest
  expect(request.postDataJSON()).toMatchObject({
    formulas: [{ field_key: "gross", formula: "normal_pay +" }],
  })

  await expect(
    page.getByTestId("scheme-formula-editor-server-errors"),
  ).toContainText("formula_syntax_error")
  await expect(page.getByTestId("scheme-formula-row-gross")).toContainText(
    "默认",
  )
  await expect(page.getByTestId("scheme-revision-1")).toBeVisible()
  await expect(page.getByTestId("scheme-revision-2")).toHaveCount(0)
})

test("edits scheme metadata, shows revisions, and deactivates an unreferenced scheme", async ({
  page,
}) => {
  await openWithFreshCompany(page)
  const { name } = await createScheme(page)

  await page.getByTestId("scheme-edit-button").click()
  const editDrawer = page.getByRole("dialog").filter({
    has: page.getByRole("heading", { name: `编辑计算方案 · ${name}` }),
  })
  await expect(editDrawer).toBeVisible()
  await editDrawer.getByLabel(/^方案名称/).fill(`${name}（新）`)
  await editDrawer.getByTestId("scheme-edit-change-note").fill("更名")
  await editDrawer.getByRole("button", { name: "保存", exact: true }).click()

  await expect(page.getByTestId("calc-scheme-detail")).toContainText(
    `${name}（新）`,
  )
  await expect(page.getByTestId("scheme-revision-2")).toContainText("更名")

  await expect(
    page.getByRole("heading", { name: `编辑计算方案 · ${name}` }),
  ).toHaveCount(0)
  await expect(page.locator('[data-slot="sheet-content"]')).toHaveCount(0)
  await page.getByTestId("scheme-edit-button").click()
  const reopenedDrawer = page.getByRole("dialog").filter({
    has: page.getByRole("heading", { name: `编辑计算方案 · ${name}（新）` }),
  })
  await expect(reopenedDrawer).toBeVisible()
  await reopenedDrawer.getByTestId("scheme-active-switch").click()
  await reopenedDrawer
    .getByRole("button", { name: "保存", exact: true })
    .click()
  await expect(page.getByTestId("calc-scheme-detail")).toContainText("停用")
})
