import { expect, test } from "@playwright/test"

const GLOBALS_PATH = "/payroll/config/globals"

const uniqueKey = (prefix: string) =>
  `${prefix}_${Math.random().toString(36).slice(2, 8)}`

test("lists the seeded statutory parameters without a company selector", async ({
  page,
}) => {
  await page.goto(GLOBALS_PATH)

  const table = page.getByTestId("global-param-table")
  await expect(table).toContainText("个税起征点")
  await expect(table).toContainText("tax_threshold")
  await expect(table).toContainText("社保费率（个人部分）")
  await expect(table).toContainText("保密津贴档")
  await expect(table).toContainText("高温津贴档")

  // The page is system-wide: the workday page requires a company, this one
  // renders its list regardless of the selected company.
  await expect(page.getByRole("heading", { name: "全局参数" })).toBeVisible()
})

test("creates a numeric parameter, edits it, and deactivates it", async ({
  page,
}) => {
  const key = uniqueKey("meal")
  const label = `餐补标准 ${key.slice(5).toUpperCase()}`

  await page.goto(GLOBALS_PATH)
  await page
    .getByRole("button", { name: "新增全局参数", exact: true })
    .first()
    .click()
  await expect(
    page.getByRole("heading", { name: "新增全局参数" }),
  ).toBeVisible()

  await page.getByRole("textbox", { name: "参数键 *" }).fill(key)
  await page.getByRole("textbox", { name: "显示名 *" }).fill(label)
  await page.getByRole("textbox", { name: "分组 *" }).fill("subsidy")
  await page.getByTestId("global-number-value").fill("300.50")
  await page.getByRole("textbox", { name: "备注" }).fill("自定义餐补口径")
  await page.getByRole("button", { name: "新增参数" }).click()

  await expect(page.getByTestId("global-param-table")).toContainText(key)
  await expect(page.getByTestId("global-param-detail")).toContainText(label)
  await expect(page.getByTestId("global-param-value")).toHaveText("300.5")
  await expect(page.getByTestId("global-revision-1")).toBeVisible()
  await expect(page.getByTestId("global-revision-1")).toContainText(
    "数值：300.5",
  )

  await page.getByRole("button", { name: "编辑参数" }).click()
  await expect(
    page.getByRole("heading", { name: `编辑全局参数 · ${label}` }),
  ).toBeVisible()
  await page.getByTestId("global-number-value").fill("350")
  await page.getByLabel("修订说明").fill("调标")
  await page.getByRole("button", { name: "保存", exact: true }).click()

  await expect(page.getByTestId("global-param-value")).toHaveText("350")
  await expect(page.getByTestId("global-revision-2")).toContainText("数值：350")
  await expect(page.getByTestId("global-revision-2")).toContainText("调标")

  await page.getByRole("button", { name: "编辑参数" }).click()
  await page.getByRole("switch", { name: "全局参数启用状态" }).click()
  await page.getByRole("button", { name: "保存", exact: true }).click()

  await expect(page.getByTestId("global-param-detail")).toContainText("停用")
})

test("creates a JSON parameter and rejects invalid JSON", async ({ page }) => {
  const key = uniqueKey("tier")
  const label = `餐补档 ${key.slice(5).toUpperCase()}`
  const tiers = [{ key: "a", label: "甲档", amount: 10 }]

  await page.goto(GLOBALS_PATH)
  await page
    .getByRole("button", { name: "新增全局参数", exact: true })
    .first()
    .click()

  await page.getByRole("textbox", { name: "参数键 *" }).fill(key)
  await page.getByRole("textbox", { name: "显示名 *" }).fill(label)
  await page.getByRole("textbox", { name: "分组 *" }).fill("subsidy")
  await page.getByLabel("值类型").click()
  await page.getByRole("option", { name: "JSON", exact: true }).click()

  await page.getByTestId("global-json-value").fill("[{bad json")
  await page.getByRole("button", { name: "新增参数" }).click()
  await expect(page.getByText("JSON 格式无效")).toBeVisible()

  await page.getByTestId("global-json-value").fill(JSON.stringify(tiers))
  await page.getByRole("button", { name: "新增参数" }).click()

  await expect(page.getByTestId("global-param-table")).toContainText(key)
  await expect(page.getByTestId("global-param-value")).toContainText(
    '"amount": 10',
  )
  await expect(page.getByTestId("global-revision-1")).toContainText(
    'JSON：[{"key":"a","label":"甲档","amount":10}]',
  )
})
