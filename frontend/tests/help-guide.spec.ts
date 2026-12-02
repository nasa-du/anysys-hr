import { expect, type Page, test } from "@playwright/test"

const GUIDE_PATH = "/help/guide"

async function openGuide(page: Page) {
  await page.goto("/help")
  await expect(page).toHaveURL(/\/help\/guide$/)
  await expect(
    page.getByRole("heading", { name: "操作指南", exact: true }),
  ).toBeVisible()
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
    await expect(page.locator(".help-content table")).toBeVisible()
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
