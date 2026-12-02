import { readFile } from "node:fs/promises"

import { expect, type Page, test } from "@playwright/test"

import { createCompany } from "./utils/api"
import { setActiveCompany } from "./utils/company"
import { randomCompanyCode, randomCompanyName } from "./utils/random"

const GUIDE_PATH = "/help/guide"

const ATTENDANCE_TEMPLATE_TARGETS = [
  "attendance/punch/blank",
  "attendance/punch/sample",
  "attendance/trip/blank",
  "attendance/trip/sample",
  "attendance/ot/blank",
  "attendance/ot/sample",
  "attendance/leave/blank",
  "attendance/leave/sample",
]

const PAYROLL_TEMPLATE_TARGETS = ["payroll/blank", "payroll/sample"]

async function openGuide(page: Page) {
  await page.goto("/help")
  await expect(page).toHaveURL(/\/help\/guide$/)
  await expect(
    page.getByRole("heading", { name: "操作指南", exact: true }),
  ).toBeVisible()
}

/** Assert Appendix A exposes exactly the expected download targets. */
async function expectTemplateTargets(
  page: Page,
  prefix: string,
  targets: string[],
) {
  const links = page.locator(
    `.help-content a[data-download-target^="${prefix}/"]`,
  )
  await expect(links).toHaveCount(targets.length)

  const found = await links.evaluateAll((elements) =>
    elements.map((element) => element.getAttribute("data-download-target")),
  )
  expect(new Set(found)).toEqual(new Set(targets))
  await expect(
    page.locator('.help-content a[data-download-template="unknown"]'),
  ).toHaveCount(0)
}

/** Click every target and assert each produces a real xlsx download. */
async function downloadTemplates(page: Page, targets: string[]) {
  const filenames = new Set<string>()
  for (const target of targets) {
    const link = page.locator(`[data-download-target="${target}"]`)
    await expect(link).toBeVisible()
    await expect(link).toHaveAttribute("data-download-template", "known")

    const [download] = await Promise.all([
      page.waitForEvent("download"),
      link.click(),
    ])

    filenames.add(download.suggestedFilename())
    expect(download.suggestedFilename()).toMatch(/\.xlsx$/)
    const downloadPath = await download.path()
    expect(downloadPath).not.toBeNull()
    const content = await readFile(downloadPath as string)
    expect(content.length).toBeGreaterThan(0)
    expect(content.subarray(0, 2).toString()).toBe("PK")
  }
  return filenames
}

test.describe("操作指南：未登录", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  test("访问操作指南会跳转到登录页", async ({ page }) => {
    await page.goto(GUIDE_PATH)

    await expect(page).toHaveURL(/\/login$/)
    await expect(page.getByTestId("email-input")).toBeVisible()
  })
})

test.describe("操作指南：外壳", () => {
  test("侧边栏「帮助 → 操作指南」可进入并高亮", async ({ page }) => {
    await page.goto("/")
    await expect(page.getByText("帮助", { exact: true })).toBeVisible()

    const link = page.getByRole("link", {
      name: "操作指南",
      exact: true,
    })
    await expect(link).toBeVisible()
    await link.click()

    await expect(page).toHaveURL(/\/help\/guide$/)
    await expect(page).toHaveTitle("操作指南 - AnySys")
    await expect(
      page.getByRole("heading", { name: "操作指南", exact: true }),
    ).toBeVisible()
    await expect(link).toHaveAttribute("data-active", "true")
    await expect(page.getByText("最后更新：2026-12-02")).toBeVisible()
    await expect(page.locator(".help-content table").first()).toBeVisible()
    await expect(page.locator(".help-content details")).toBeVisible()
  })

  test("目录锚点与标题一致，点击后当前小节高亮", async ({ page }) => {
    await openGuide(page)

    const toc = page.locator(".help-toc-desktop")
    const tocHrefs = await toc
      .locator("a")
      .evaluateAll((links) =>
        links.map((link) => link.getAttribute("href") ?? ""),
      )

    expect(tocHrefs.length).toBeGreaterThan(0)
    expect(tocHrefs[0]).toBe("#开始之前")

    const contentAnchorHrefs = await page
      .locator('.help-content a[href^="#"]')
      .evaluateAll((links) =>
        links.map((link) => link.getAttribute("href") ?? ""),
      )
    const missingTargets = await page.evaluate(
      (hrefs) =>
        hrefs.filter((href) => {
          if (!href.startsWith("#")) return true
          return (
            document.getElementById(decodeURIComponent(href.slice(1))) === null
          )
        }),
      [...tocHrefs, ...contentAnchorHrefs],
    )
    expect(missingTargets).toEqual([])

    expect(
      await toc.evaluate((element) => getComputedStyle(element).position),
    ).toBe("sticky")

    await toc.getByRole("link", { name: "数据如何流转" }).click()

    await expect(
      page.getByRole("heading", { name: "数据如何流转" }),
    ).toBeVisible()
    await expect
      .poll(() => page.evaluate(() => decodeURIComponent(location.hash)))
      .toBe("#数据如何流转")
    await expect(
      toc.getByRole("link", { name: "数据如何流转" }),
    ).toHaveAttribute("aria-current", "location")
  })

  test("移动端目录可折叠", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await openGuide(page)

    const desktopToc = page.locator(".help-toc-desktop")
    const mobileToc = page.locator(".help-toc-mobile")

    await expect(desktopToc).toBeHidden()
    await expect(mobileToc).toBeVisible()

    const mobileLink = mobileToc.getByRole("link", { name: "数据如何流转" })
    await expect(mobileLink).toBeHidden()

    await mobileToc.getByText("本页目录", { exact: true }).click()

    await expect(mobileLink).toBeVisible()
    await mobileLink.click()
    await expect
      .poll(() => page.evaluate(() => decodeURIComponent(location.hash)))
      .toBe("#数据如何流转")
  })

  test("站内链接使用单页导航，不整页刷新", async ({ page }) => {
    await openGuide(page)

    await page.evaluate(() => {
      ;(window as Window & { __helpSpaMarker?: string }).__helpSpaMarker =
        "kept"
    })

    await page.getByRole("link", { name: "「公司」页面", exact: true }).click()

    await expect(page).toHaveURL(/\/companies$/)
    await expect(
      page.getByRole("heading", { name: "公司", exact: true }),
    ).toBeVisible()
    const marker = await page.evaluate(
      () => (window as Window & { __helpSpaMarker?: string }).__helpSpaMarker,
    )
    expect(marker).toBe("kept")
  })

  test("打印时隐藏侧边栏、页头与目录，并展开折叠内容", async ({ page }) => {
    await openGuide(page)

    const sidebarLink = page.getByRole("link", {
      name: "仪表盘",
      exact: true,
    })
    const header = page.locator("[data-app-header]")
    const pageHeader = page.locator(".help-page-header")
    const toc = page.locator(".help-toc-desktop")
    const details = page.locator(".help-content details").first()

    await expect(sidebarLink).toBeVisible()
    await expect(header).toBeVisible()
    await expect(pageHeader).toBeVisible()
    await expect(toc).toBeVisible()
    await expect(details).not.toHaveAttribute("open")

    await page.emulateMedia({ media: "print" })

    await expect(sidebarLink).toBeHidden()
    await expect(header).toBeHidden()
    await expect(pageHeader).toBeHidden()
    await expect(toc).toBeHidden()
    await expect(details).toHaveAttribute("open", "")
    await expect(
      page.getByRole("heading", { name: "开始之前", exact: true }),
    ).toBeVisible()

    await page.emulateMedia({ media: "screen" })

    await expect(sidebarLink).toBeVisible()
    await expect(details).not.toHaveAttribute("open")
  })
})

test.describe("操作指南：导入模板下载", () => {
  test("附录 A 提供四类考勤模板的空白与示例链接", async ({ page }) => {
    await openGuide(page)

    await expectTemplateTargets(page, "attendance", ATTENDANCE_TEMPLATE_TARGETS)
  })

  test("8 个考勤模板都能下载为可打开的 xlsx 文件", async ({ page }) => {
    await openGuide(page)

    const filenames = await downloadTemplates(page, ATTENDANCE_TEMPLATE_TARGETS)
    expect(filenames.size).toBe(ATTENDANCE_TEMPLATE_TARGETS.length)
  })

  test("附录 A 的薪资模板按当前公司下载", async ({ page }) => {
    const company = await createCompany({
      company_code: randomCompanyCode(),
      company_name: randomCompanyName(),
    })
    await setActiveCompany(page, company.id)
    await openGuide(page)
    await expect(
      page.getByRole("combobox", { name: "切换公司" }),
    ).toContainText(company.company_name)

    await expectTemplateTargets(page, "payroll", PAYROLL_TEMPLATE_TARGETS)

    const [request, filenames] = await Promise.all([
      page.waitForRequest(
        (candidate) =>
          candidate.method() === "GET" &&
          candidate.url().includes("/payroll/imports/template"),
      ),
      downloadTemplates(page, PAYROLL_TEMPLATE_TARGETS),
    ])
    expect(request.url()).toContain(`company_id=${company.id}`)
    expect(request.url()).toContain("variant=blank")
    expect(filenames.size).toBe(PAYROLL_TEMPLATE_TARGETS.length)
  })
})
