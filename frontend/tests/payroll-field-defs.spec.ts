import { expect, type Page, test } from "@playwright/test"

import {
  createCalcScheme,
  createCompany,
  createFieldDef,
  ensureSystemFieldDefault,
  replaceCalcSchemeFormulas,
  updateFieldDefDefault,
} from "./utils/api"
import { setActiveCompany } from "./utils/company"
import { randomCompanyCode, randomCompanyName } from "./utils/random"

const FIELDS_PATH = "/payroll/config/fields"

const uniqueSuffix = () => Math.random().toString(36).slice(2, 8)

async function openWithFreshCompany(page: Page) {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  await ensureSystemFieldDefault("net", "ROUND(gross + deduct_sum, 2)")
  await setActiveCompany(page, company.id)
  await page.goto(FIELDS_PATH)
  await expect(page.getByTestId("field-def-table")).toBeVisible()
  return company
}

/** Search for the net field and select it after the debounced filter applies. */
async function selectNetField(page: Page) {
  await page.getByLabel("搜索薪资字段").fill("实发工资")
  const table = page.getByTestId("field-def-table")
  await expect(table).not.toContainText("基本工资(实)")
  await expect(table).toContainText("实发工资")
  await page.getByRole("button", { name: "查看", exact: true }).first().click()
}

test("lists the seeded fields, five categories, and filters by category and visibility", async ({
  page,
}) => {
  await openWithFreshCompany(page)

  const table = page.getByTestId("field-def-table")
  await expect(table).toContainText("基本工资(实)")
  await expect(table).toContainText("高温补贴(实)")
  await expect(table).toContainText("实发工资")
  await expect(table).toContainText("工作日满勤")

  for (const category of [
    "earning",
    "addon",
    "deduction",
    "total",
    "reference",
  ]) {
    await expect(page.getByTestId(`field-category-${category}`)).toBeVisible()
  }

  await page.getByLabel("类别筛选").click()
  await page.getByRole("option", { name: "参考项", exact: true }).click()
  await expect(table).toContainText("工作日满勤")
  await expect(table).not.toContainText("基本工资(实)")

  await page.getByLabel("类别筛选").click()
  await page.getByRole("option", { name: "全部类别", exact: true }).click()
  await expect(table).toContainText("基本工资(实)")

  await page.getByLabel("搜索薪资字段").fill("基本工资")
  await page.getByLabel("显示筛选").click()
  await page.getByRole("option", { name: "隐藏", exact: true }).click()
  await expect(page.getByTestId("empty-state")).toContainText("没有匹配的字段")
  await page.getByRole("button", { name: "清除筛选" }).click()
  await expect(table).toContainText("基本工资(实)")
})

test("creates a custom formula field, saves ASCII keys, and live-trials with Chinese labels", async ({
  page,
}) => {
  await openWithFreshCompany(page)
  const suffix = uniqueSuffix()
  const fieldKey = `meal_formula_${suffix}`
  const label = `餐补公式 ${suffix.toUpperCase()}`

  await page.getByTestId("field-create-button").click()
  await expect(page.getByRole("heading", { name: "新增字段" })).toBeVisible()

  await page.getByLabel(/^字段键/).fill(fieldKey)
  await page.getByLabel(/^字段名/).fill(label)
  await page
    .getByTestId("new-field-formula-input")
    .fill("ROUND(基本工资(实) * 0.02, 2)")
  await expect(page.getByTestId("new-field-formula-ascii")).toContainText(
    "ROUND(base_pay * 0.02, 2)",
  )

  const createRequest = page.waitForRequest(
    (request) =>
      request.method() === "POST" &&
      request.url().endsWith("/api/v1/payroll/field-defs/"),
  )
  await page.getByTestId("field-create-submit").click()
  const request = await createRequest
  expect(request.postDataJSON()).toMatchObject({
    field_key: fieldKey,
    label,
    category: "addon",
    calc_mode: "formula",
    default_formula: "ROUND(base_pay * 0.02, 2)",
  })

  const detail = page.getByTestId("field-def-detail")
  await expect(detail).toContainText(label)
  await expect(page.getByTestId("field-saved-formula")).toContainText(
    "ROUND(base_pay * 0.02, 2)",
  )
  await expect(page.getByTestId("field-revision-1")).toBeVisible()

  const editor = page.getByTestId("field-formula-input")
  await expect(editor).toHaveValue("ROUND(基本工资(实) * 0.02, 2)")
  await expect(page.getByTestId("formula-trial-result")).toContainText(
    "合成样例",
  )
  await expect(
    page.getByTestId(`formula-trial-field-${fieldKey}`),
  ).toContainText("100.00")
  await expect(page.getByTestId("field-formula-dependencies")).toContainText(
    "base_pay",
  )
  await expect(page.getByTestId("field-formula-dependencies")).toContainText(
    "计算顺序",
  )

  await page.getByTestId("field-formula-insert-base_pay").click()
  await expect(editor).toHaveValue(/基本工资\(实\)/)

  await page.getByTestId("field-edit-button").click()
  await expect(
    page.getByRole("heading", { name: `编辑字段 · ${label}` }),
  ).toBeVisible()
  await page.getByTestId("field-display-switch").click()
  await page.getByTestId("field-edit-change-note").fill("隐藏显示")
  await page.getByRole("button", { name: "保存", exact: true }).click()
  await expect(page.getByTestId("field-def-detail")).toContainText("隐藏")
  await expect(page.getByTestId("field-revision-2")).toContainText("隐藏显示")
})

test("creates fixed and import custom fields with derived formats", async ({
  page,
}) => {
  await openWithFreshCompany(page)
  const suffix = uniqueSuffix()
  const fixedKey = `meal_fixed_${suffix}`
  const importKey = `meal_import_${suffix}`

  await page.getByTestId("field-create-button").click()
  await expect(page.getByRole("heading", { name: "新增字段" })).toBeVisible()
  await page.getByLabel(/^字段键/).fill(fixedKey)
  await page.getByLabel(/^字段名/).fill(`固定餐补 ${suffix.toUpperCase()}`)
  await page.getByLabel("计算方式").click()
  await page.getByRole("option", { name: "固定值", exact: true }).click()
  await page.getByLabel(/^固定金额/).fill("200.00")
  await page.getByTestId("field-create-submit").click()

  const detail = page.getByTestId("field-def-detail")
  await expect(detail).toContainText("固定餐补")
  await expect(detail).toContainText("200.00")
  await expect(page.getByTestId("field-revision-1")).toBeVisible()
  await expect(page.getByRole("heading", { name: "新增字段" })).toHaveCount(0)

  await page.getByTestId("field-create-button").click()
  await expect(page.getByRole("heading", { name: "新增字段" })).toBeVisible()
  await page.getByLabel(/^字段键/).fill(importKey)
  await page.getByLabel(/^字段名/).fill(`导入餐补 ${suffix.toUpperCase()}`)
  await page.getByLabel("计算方式").click()
  await page.getByRole("option", { name: "导入", exact: true }).click()
  await page.getByTestId("field-create-submit").click()

  await expect(page.getByTestId("field-def-detail")).toContainText("导入餐补")
  await expect(page.getByTestId("field-def-detail")).toContainText(importKey)
})

test("edits a scheme override, warns when its default changes, and uses scheme context for the trial", async ({
  page,
}) => {
  const company = await openWithFreshCompany(page)
  const suffix = uniqueSuffix()
  const code = `OVR${suffix.toUpperCase()}`
  const customKey = `meal_warning_${suffix}`
  const customLabel = `餐补告警 ${suffix.toUpperCase()}`
  const customField = await createFieldDef({
    field_key: customKey,
    label: customLabel,
    default_formula: "ROUND(base_pay * 0.02, 2)",
  })
  const scheme = await createCalcScheme({
    company_id: company.id,
    calc_code: code,
    calc_name: `覆盖方案 ${suffix.toUpperCase()}`,
  })
  await replaceCalcSchemeFormulas(scheme.id, scheme.revision_no, [
    { field_key: customKey, formula: "base_pay * 0.05" },
  ])
  await page.reload()
  await expect(page.getByTestId("field-def-table")).toBeVisible()

  await selectNetField(page)

  const overrideCard = page.getByTestId("field-scheme-overrides")
  await expect(overrideCard).toContainText(code)
  const editor = page.getByTestId("field-scheme-override-editor-input")
  await expect(editor).toHaveValue(/应发工资/)
  await expect(page.getByTestId("field-scheme-override-source")).toHaveText(
    "默认",
  )
  await expect(page.getByLabel("字段试算方案")).toContainText(code)

  await editor.fill("应发工资 + 100")
  const saveRequest = page.waitForRequest(
    (request) =>
      request.method() === "PUT" && request.url().endsWith("/formulas/"),
  )
  await page.getByTestId("field-scheme-override-save").click()
  const request = await saveRequest
  expect(request.postDataJSON().formulas).toEqual(
    expect.arrayContaining([
      { field_key: customKey, formula: "base_pay * 0.05" },
      { field_key: "net", formula: "gross + 100" },
    ]),
  )
  await expect(page.getByTestId("field-scheme-override-source")).toHaveText(
    "覆盖",
  )

  // The custom default changes after the scheme's last revision, so the saved
  // override is stale and the scheme page must warn about the changed default.
  await updateFieldDefDefault(
    customField.id,
    customField.revision_no,
    "ROUND(base_pay * 0.03, 2)",
  )

  await page.goto("/payroll/config/calc-schemes")
  await expect(page.getByTestId("calc-scheme-table")).toContainText(code)
  const warning = page.getByTestId("scheme-default-changed-warning")
  await expect(warning).toContainText(customLabel)
  await expect(warning).not.toContainText("实发工资")
})

test("shows formula errors and restores the shipped default formula", async ({
  page,
}) => {
  await openWithFreshCompany(page)

  await selectNetField(page)

  const editor = page.getByTestId("field-formula-input")
  await expect(editor).toHaveValue(/应发工资/)
  await expect(editor).toHaveValue(/扣减项小计/)

  await editor.fill("应发工资 +")
  await expect(page.getByTestId("formula-trial-errors")).toContainText(
    "formula_syntax_error",
  )
  await expect(page.getByTestId("formula-trial-errors")).toContainText("位置")

  await page.getByTestId("field-formula-restore").click()
  await expect(editor).toHaveValue(/应发工资 \+ 扣减项小计/)
  await expect(page.getByTestId("field-formula-restore")).toContainText(
    "恢复默认",
  )

  const saveRequest = page.waitForRequest(
    (request) =>
      request.method() === "PATCH" &&
      request.url().includes("/api/v1/payroll/field-defs/"),
  )
  await page.getByTestId("field-formula-save").click()
  const request = await saveRequest
  expect(request.postDataJSON()).toMatchObject({
    default_formula: "ROUND(gross + deduct_sum, 2)",
  })
  await expect(page.getByTestId("field-saved-formula")).toContainText(
    "ROUND(gross + deduct_sum, 2)",
  )
  await expect(page.getByTestId("field-revision-1")).toBeVisible()
})
