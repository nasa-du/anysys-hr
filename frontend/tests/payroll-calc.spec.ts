import { expect, type Page, test } from "@playwright/test"

import type { FieldDefPublic, SalaryFieldCategory } from "../src/client"
import {
  assemblePosition,
  bootstrapAttendanceCompany,
  confirmMonth,
  createCalcScheme,
  createComposition,
  createWorkdayParam,
  lockMonth,
  readAllFieldDefs,
  replaceCalcSchemeFormulas,
  tryCalculatePayrollMonth,
} from "./utils/api"
import { setActiveCompany } from "./utils/company"
import {
  randomCalcSchemeCode,
  randomCompositionCode,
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
 * Custom payroll fields are global to the system, so another test may have
 * created an active addon/earning/deduction field since this run started.
 * The subtotal formulas must include every active field in their category or
 * the consistency gate correctly fails the calculation. Build the overrides
 * from the live catalog instead of assuming the seeded system fields.
 */
async function schemeFormulas(): Promise<
  Array<{ field_key: string; formula: string }>
> {
  const fields = await readAllFieldDefs()
  const active = (category: SalaryFieldCategory) =>
    fields
      .filter(
        (field: FieldDefPublic) =>
          field.is_active && field.category === category,
      )
      .map((field) => field.field_key)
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

async function openCalc(page: Page) {
  await page.goto(`/payroll/calc?month=${MONTH}`)
  await expect(
    page.getByRole("heading", { name: "核算与确认", exact: true }),
  ).toBeVisible()
  await expect(page.getByTestId("calc-workspace")).toBeVisible()
}

function summaryBadge(page: Page) {
  return page
    .getByTestId("calc-month-summary")
    .getByTestId("payroll-status-badge")
}

test("the calc page calculates, confirms, pays, unlocks, and recalculates all", async ({
  page,
}) => {
  const boot = await bootstrapAttendanceCompany({
    workDates: WORK_DATES,
    month: MONTH,
  })
  await configurePayroll(boot.position.id, boot.company.id)
  await confirmMonth(boot.company.id, MONTH)
  await lockMonth(boot.company.id, MONTH)
  await setActiveCompany(page, boot.company.id)

  await openCalc(page)

  await expect(page.getByTestId("checklist-attendance_locked")).toContainText(
    "通过",
  )
  await expect(page.getByTestId("checklist-position_configured")).toContainText(
    "通过",
  )
  await expect(page.getByTestId("gate-核算")).toContainText("可以")
  await expect(page.getByTestId("checklist-warnings")).toHaveCount(0)

  const actions = page.getByTestId("calc-actions")
  await actions.getByRole("button", { name: "核算", exact: true }).click()
  await expect(summaryBadge(page)).toHaveText("已核算")
  await expect(page.getByTestId("calc-run-history")).toContainText("成功")
  await expect(page.getByTestId("calc-run-history")).toContainText("首次")

  await actions.getByRole("button", { name: "确认", exact: true }).click()
  await expect(summaryBadge(page)).toHaveText("已确认")
  await expect(page.getByTestId("month-events")).toContainText("确认")

  await actions.getByRole("button", { name: "取消确认", exact: true }).click()
  await expect(summaryBadge(page)).toHaveText("已核算")
  await expect(page.getByTestId("month-events")).toContainText("取消确认")
  await actions.getByRole("button", { name: "确认", exact: true }).click()
  await expect(summaryBadge(page)).toHaveText("已确认")

  await actions.getByRole("button", { name: "发放", exact: true }).click()
  await expect(summaryBadge(page)).toHaveText("已发放")
  await expect(page.getByTestId("month-snapshots")).toContainText("版本 v1")
  await expect(page.getByTestId("month-events")).toContainText("发放")

  await actions.getByRole("button", { name: "解锁", exact: true }).click()
  const unlockDialog = page.getByTestId("unlock-dialog")
  await expect(unlockDialog).toBeVisible()
  await unlockDialog.getByLabel("解锁原因").fill("补发调整")
  await page.getByTestId("unlock-submit").click()
  await expect(summaryBadge(page)).toHaveText("已确认")
  await expect(page.getByTestId("month-events")).toContainText("补发调整")
  await expect(page.getByTestId("month-snapshots")).toContainText("版本 v1")

  await actions.getByRole("button", { name: "全部重算", exact: true }).click()
  await expect(page.getByTestId("recalc-all-result")).toContainText("已跳过")
  await expect(page.getByTestId("recalc-all-result")).toContainText(
    "请先取消确认",
  )
})

test("a failed calculation is retained and shown with its blockers", async ({
  page,
}) => {
  const boot = await bootstrapAttendanceCompany({
    workDates: WORK_DATES,
    month: MONTH,
  })
  await configurePayroll(boot.position.id, boot.company.id)
  await setActiveCompany(page, boot.company.id)

  const code = await tryCalculatePayrollMonth(boot.company.id, MONTH)
  expect(code).toBe("attendance_month_not_locked")

  await openCalc(page)
  await expect(page.getByTestId("checklist-attendance_locked")).toContainText(
    "阻塞",
  )
  await expect(page.getByTestId("gate-核算")).toContainText("不可")
  await expect(page.getByTestId("calc-run-history")).toContainText("失败")
  await expect(page.getByTestId("calc-run-history")).toContainText(
    "attendance_month_not_locked",
  )

  await page.getByRole("button", { name: "查看详情" }).click()
  const detail = page.getByTestId("calc-run-detail")
  await expect(detail).toBeVisible()
  await expect(detail).toContainText("attendance_month_not_locked")
  await page.keyboard.press("Escape")
  await expect(detail).toHaveCount(0)

  await confirmMonth(boot.company.id, MONTH)
  await lockMonth(boot.company.id, MONTH)
  await page.reload()

  await expect(page.getByTestId("checklist-attendance_locked")).toContainText(
    "通过",
  )
  await expect(page.getByTestId("calc-run-history")).toContainText("失败")
  await page
    .getByTestId("calc-actions")
    .getByRole("button", { name: "核算", exact: true })
    .click()
  await expect(page.getByTestId("calc-run-history")).toContainText("成功")
  await expect(page.getByTestId("calc-run-status").first()).toHaveText("成功")
})

test("the page shows an empty history for a fresh month", async ({ page }) => {
  const boot = await bootstrapAttendanceCompany({ month: MONTH })
  await configurePayroll(boot.position.id, boot.company.id)
  await setActiveCompany(page, boot.company.id)

  await openCalc(page)

  await expect(page.getByTestId("calc-run-history")).toContainText(
    "暂无核算批次",
  )
  await expect(page.getByTestId("month-events")).toContainText("暂无月份事件")
  await expect(page.getByTestId("month-snapshots")).toContainText(
    "暂无发放快照",
  )
  await expect(page.getByTestId("checklist-attendance_locked")).toContainText(
    "阻塞",
  )
  await expect(page.getByTestId("checklist-position_configured")).toContainText(
    "通过",
  )
})
