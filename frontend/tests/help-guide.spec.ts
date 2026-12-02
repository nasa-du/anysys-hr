import { readdir, readFile } from "node:fs/promises"
import { join } from "node:path"
import { fileURLToPath } from "node:url"

import { expect, type Page, test } from "@playwright/test"

import { HELP_TEMPLATES } from "../src/content/help/downloads"
import { createCompany } from "./utils/api"
import { setActiveCompany } from "./utils/company"
import { createUser } from "./utils/privateApi"
import {
  randomCompanyCode,
  randomCompanyName,
  randomEmail,
  randomPassword,
} from "./utils/random"
import { logInUser } from "./utils/user"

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

const APPENDIX_A = "附录 A：导入模板下载"

/** Every top-level section the guide promises, in reading order. */
const GUIDE_SECTIONS = [
  "开始之前",
  "新建公司与组织",
  "考勤准备",
  "排班",
  "考勤导入与月结",
  "薪资配置",
  "薪资月度处理",
  "报表与导出",
  APPENDIX_A,
  "附录 B：状态流转与常见卡点",
]

const HELP_CONTENT_DIR = fileURLToPath(
  new URL("../src/content/help/", import.meta.url),
)

/** The dev server may still be compiling a lazy route on a cold visit. */
const SLOW_ROUTE_TIMEOUT_MS = 15_000

/** Read every help Markdown file as filename → contents. */
async function readHelpContentFiles(): Promise<Record<string, string>> {
  const names = (await readdir(HELP_CONTENT_DIR)).filter((name) =>
    name.endsWith(".md"),
  )
  const entries = await Promise.all(
    names.map(
      async (name) =>
        [name, await readFile(join(HELP_CONTENT_DIR, name), "utf8")] as const,
    ),
  )
  return Object.fromEntries(entries)
}

function downloadTargetsIn(markdown: string): string[] {
  return Array.from(
    markdown.matchAll(/\]\(download:([^)\s]+)\)/g),
    (match) => match[1],
  )
}

async function expectGuideLoaded(page: Page) {
  await expect(page).toHaveURL(/\/help\/guide$/, {
    timeout: SLOW_ROUTE_TIMEOUT_MS,
  })
  await expect(
    page.getByRole("heading", { name: "操作指南", exact: true }),
  ).toBeVisible({ timeout: SLOW_ROUTE_TIMEOUT_MS })
}

async function openGuide(page: Page) {
  await page.goto(GUIDE_PATH)
  await expectGuideLoaded(page)
}

/** Assert Appendix A exposes exactly the expected download targets. */
async function expectTemplateTargets(
  page: Page,
  prefix: string,
  targets: string[],
) {
  const appendix = await readStageSection(page, APPENDIX_A)
  const found = appendix.downloadTargets.filter((target) =>
    target.startsWith(`${prefix}/`),
  )
  expect(found.length).toBe(targets.length)
  expect(new Set(found)).toEqual(new Set(targets))
  await expect(
    page.locator('.help-content a[data-download-template="unknown"]'),
  ).toHaveCount(0)
}

/** Click every target and assert each produces a real xlsx download. */
async function downloadTemplates(page: Page, targets: string[]) {
  const filenames = new Set<string>()
  for (const target of targets) {
    // Appendix A is the last section with download links; earlier stages may
    // link the same registry entry, so click the appendix copy.
    const link = page.locator(`[data-download-target="${target}"]`).last()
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

  test("访问 /help 与操作指南都会跳转到登录页", async ({ page }) => {
    for (const path of ["/help", GUIDE_PATH]) {
      await page.goto(path)

      await expect(page).toHaveURL(/\/login$/)
      await expect(page.getByTestId("email-input")).toBeVisible()
    }
  })
})

test.describe("操作指南：普通用户", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  let email: string
  let password: string

  test.beforeAll(async () => {
    email = randomEmail()
    password = randomPassword()
    await createUser({ email, password })
  })

  test("登录后所有用户都能看到并打开操作指南", async ({ page }) => {
    await logInUser(page, email, password)

    const link = page.getByRole("link", { name: "操作指南", exact: true })
    await expect(link).toBeVisible()
    await link.click()

    await expectGuideLoaded(page)
    await expect(page.getByText("帮助", { exact: true })).toBeVisible()
  })
})

test.describe("操作指南：外壳", () => {
  test("「/help」入口重定向到操作指南", async ({ page }) => {
    await page.goto("/help")
    await expectGuideLoaded(page)
  })

  test("侧边栏「帮助 → 操作指南」可进入并高亮", async ({ page }) => {
    await page.goto("/")
    await expect(page.getByText("帮助", { exact: true })).toBeVisible()

    const link = page.getByRole("link", {
      name: "操作指南",
      exact: true,
    })
    await expect(link).toBeVisible()
    await link.click()

    await expectGuideLoaded(page)
    await expect(page).toHaveTitle("操作指南 - AnySys", {
      timeout: SLOW_ROUTE_TIMEOUT_MS,
    })
    await expect(
      page.getByRole("heading", { name: "操作指南", exact: true }),
    ).toBeVisible()
    await expect(link).toHaveAttribute("data-active", "true")
    await expect(page.getByText("最后更新：2026-12-02")).toBeVisible()
    await expect(page.locator(".help-content table").first()).toBeVisible()
    await expect(page.locator(".help-content details").first()).toBeVisible()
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

type StageContract = {
  heading: string
  /** The first stage has no previous-stage link. */
  previous?: string
  next: string
  /** The anchor slug when it differs from the heading text. */
  nextHash?: string
}

const STAGES: StageContract[] = [
  { heading: "开始之前", next: "新建公司与组织" },
  { heading: "新建公司与组织", previous: "开始之前", next: "考勤准备" },
  {
    heading: "考勤准备",
    previous: "新建公司与组织",
    next: "排班",
  },
  { heading: "排班", previous: "考勤准备", next: "考勤导入与月结" },
  {
    heading: "考勤导入与月结",
    previous: "排班",
    next: "薪资配置",
  },
  {
    heading: "薪资配置",
    previous: "考勤导入与月结",
    next: "薪资月度处理",
  },
  {
    heading: "薪资月度处理",
    previous: "薪资配置",
    next: "报表与导出",
  },
  {
    heading: "报表与导出",
    previous: "薪资月度处理",
    next: APPENDIX_A,
    nextHash: "附录-a导入模板下载",
  },
]

type StageSection = {
  text: string
  headings: string[]
  stepLabels: string[][]
  links: Array<{ text: string; href: string }>
  downloadTargets: string[]
}

/** Find a stage heading's content up to the next `##` heading. */
async function readStageSection(
  page: Page,
  stage: string,
): Promise<StageSection> {
  const heading = page.getByRole("heading", {
    name: stage,
    exact: true,
    level: 2,
  })
  await expect(heading).toBeVisible()

  return heading.evaluate((element) => {
    const texts: string[] = []
    const headings: string[] = []
    const stepLabels: string[][] = []
    const links: Array<{ text: string; href: string }> = []
    const downloadTargets: string[] = []
    let node = element.nextElementSibling
    while (node && node.tagName !== "H2") {
      texts.push(node.textContent ?? "")
      if (node.tagName === "H3") {
        headings.push(node.textContent ?? "")
      }
      if (node.tagName === "OL") {
        for (const item of Array.from(node.children)) {
          const labels = Array.from(item.querySelectorAll("strong"))
            .map((label) => label.textContent ?? "")
            .filter((label) => ["入口", "操作", "结果"].includes(label))
          // Descriptive lists (for example the data-flow overview) are not
          // procedure steps; only procedure steps carry these labels.
          if (labels.length > 0) stepLabels.push(labels)
        }
      }
      for (const anchor of Array.from(node.querySelectorAll("a"))) {
        links.push({
          text: anchor.textContent ?? "",
          href: anchor.getAttribute("href") ?? "",
        })
      }
      for (const anchor of Array.from(
        node.querySelectorAll("a[data-download-target]"),
      )) {
        const target = anchor.getAttribute("data-download-target")
        if (target) downloadTargets.push(target)
      }
      node = node.nextElementSibling
    }
    return {
      text: texts.join("\n"),
      headings,
      stepLabels,
      links,
      downloadTargets,
    }
  })
}

function expectSectionLink(section: StageSection, text: string, hash: string) {
  expect(
    section.links.some(
      (link) =>
        link.text.includes(text) &&
        decodeURIComponent(link.href) === `#${hash}`,
    ),
  ).toBe(true)
}

function expectSectionLabels(section: StageSection, labels: string[]) {
  for (const label of labels) {
    expect(section.text).toContain(label)
  }
}

function expectSectionHref(section: StageSection, text: string, href: string) {
  expect(
    section.links.some((link) => link.text === text && link.href === href),
  ).toBe(true)
}

test.describe("操作指南：阶段顺序与结构", () => {
  test("八个阶段与两个附录按顺序出现", async ({ page }) => {
    await openGuide(page)

    await expect(page.locator(".help-content h2")).toHaveText(GUIDE_SECTIONS)
  })

  test("每个阶段都有目标、前置条件、完成标志与入口、操作、结果", async ({
    page,
  }) => {
    await openGuide(page)

    const headingTexts = await page
      .locator(".help-content h2")
      .allTextContents()
    const indexes = STAGES.map(({ heading }) => headingTexts.indexOf(heading))
    expect(indexes.every((index) => index >= 0)).toBe(true)
    expect(indexes).toEqual([...indexes].sort((left, right) => left - right))

    for (const stage of STAGES) {
      const section = await readStageSection(page, stage.heading)

      expect(section.headings).toContain("目标")
      expect(section.headings).toContain("前置条件")
      expect(section.headings).toContain("完成标志")
      expect(section.stepLabels.length).toBeGreaterThan(0)

      for (const labels of section.stepLabels) {
        const positions = ["入口", "操作", "结果"].map((label) =>
          labels.indexOf(label),
        )
        expect(positions.every((index) => index >= 0)).toBe(true)
        expect(positions).toEqual(
          [...positions].sort((left, right) => left - right),
        )
      }

      if (stage.previous) {
        expectSectionLink(
          section,
          `上一阶段：${stage.previous}`,
          stage.previous,
        )
      }
      expectSectionLink(
        section,
        `下一阶段：${stage.next}`,
        stage.nextHash ?? stage.next,
      )
    }
  })

  test("考勤导入阶段覆盖四类导入、覆盖式刷新与占位员工提示", async ({
    page,
  }) => {
    await openGuide(page)
    const section = await readStageSection(page, "考勤导入与月结")

    for (const label of [
      "打卡",
      "外出/出差",
      "加班单",
      "请假/补休",
      "审批通过",
      "覆盖式刷新",
      "已确认",
      "已锁定",
      "解锁",
      APPENDIX_A,
      "示例员工一",
    ]) {
      expect(section.text).toContain(label)
    }

    expectSectionLink(section, APPENDIX_A, "附录-a导入模板下载")
  })
})

test.describe("操作指南：薪资与报表阶段", () => {
  test("薪资配置阶段覆盖系统默认与五项必做配置", async ({ page }) => {
    await openGuide(page)
    const section = await readStageSection(page, "薪资配置")

    expectSectionLabels(section, [
      "字段与公式",
      "全局参数",
      "全局法定参数",
      "32 个薪资字段",
      "10 条默认公式",
      "6 项全局法定参数",
      "新建薪资构成",
      "新建计算方案",
      "新建工作日参数",
      "装配岗位",
      "设置成本中心预算",
      "POS-DRIVER",
      "未装配",
    ])

    expect(section.headings).toEqual(
      expect.arrayContaining([
        "系统已建好的配置",
        "新建薪资构成",
        "新建计算方案",
        "新建工作日参数",
        "装配岗位",
        "设置成本中心预算",
      ]),
    )
  })

  test("薪资月度处理阶段覆盖清单、核算、确认、发放与解锁", async ({ page }) => {
    await openGuide(page)
    const section = await readStageSection(page, "薪资月度处理")

    expectSectionLabels(section, [
      "覆盖式写入",
      "输入版本",
      "核算检查项",
      "月份状态",
      "核算范围",
      "考勤已锁定",
      "岗位已装配薪资",
      "配置更新提示",
      "负实发提示",
      "待重算",
      "取消确认",
      "解锁",
      "发放快照",
      "刷新考勤并重算",
      "全部重算",
    ])

    expect(section.headings).toEqual(
      expect.arrayContaining([
        "月度输入的范围",
        "下载薪资模板",
        "导入月度输入",
        "手工录入",
        "核算前检查清单",
        "核算",
        "确认",
        "发放",
        "重算、取消确认与解锁",
      ]),
    )
  })

  test("薪资月度处理阶段提供可下载的薪资模板链接", async ({ page }) => {
    await openGuide(page)
    const section = await readStageSection(page, "薪资月度处理")

    expectSectionHref(section, "薪资空白模板", "download:payroll/blank")
    expectSectionHref(section, "薪资示例数据", "download:payroll/sample")
  })

  test("报表与导出阶段覆盖工资列表、工资条、部门汇总与成本统计", async ({
    page,
  }) => {
    await openGuide(page)
    const section = await readStageSection(page, "报表与导出")

    expectSectionLabels(section, [
      "工资列表",
      "薪资结果详情",
      "导出明细",
      "预览工资条",
      "正式工资条",
      "下载 PDF",
      "批量导出",
      "导出作业",
      "部门汇总",
      "成本统计",
      "未分配",
      "月度预算（含下级）",
    ])

    expect(section.headings).toEqual(
      expect.arrayContaining([
        "工资列表",
        "工资条",
        "批量导出工资条",
        "部门汇总",
        "成本统计",
      ]),
    )
  })

  test("附录 B 覆盖状态流转与常见卡点", async ({ page }) => {
    await openGuide(page)
    const section = await readStageSection(page, "附录 B：状态流转与常见卡点")

    expectSectionLabels(section, [
      "考勤月",
      "薪资月",
      "草稿",
      "已计算",
      "已确认",
      "已锁定",
      "已核算",
      "已发放",
      "考勤未锁定",
      "考勤来源过期",
      "岗位未装配",
      "配置过期",
      "待重算",
      "最近批次失败",
      "范围过期",
      "历史薪资月",
      "员工范围",
      "排查顺序",
    ])

    expectSectionLink(
      section,
      "上一阶段：附录 A：导入模板下载",
      "附录-a导入模板下载",
    )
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

  test("download: 注册表、Markdown 源与附录 A 三者一致且无孤立项", async ({
    page,
  }) => {
    const markdown = await readHelpContentFiles()
    const registryTargets = Object.keys(HELP_TEMPLATES)
    const expectedTargets = [
      ...ATTENDANCE_TEMPLATE_TARGETS,
      ...PAYROLL_TEMPLATE_TARGETS,
    ]

    expect(registryTargets).toHaveLength(expectedTargets.length)
    expect(new Set(registryTargets)).toEqual(new Set(expectedTargets))

    // Every download link in every content file resolves in the registry.
    const sourceTargets = Object.values(markdown).flatMap(downloadTargetsIn)
    for (const target of sourceTargets) {
      expect(HELP_TEMPLATES, `Markdown link download:${target}`).toHaveProperty(
        [target],
      )
    }

    // Appendix A is the registry's complete index: no missing entry and no
    // extra link.
    const appendixMarkdown = markdown["appendix-a-templates.md"]
    expect(appendixMarkdown, "appendix-a-templates.md is missing").toBeDefined()
    const appendixTargets = downloadTargetsIn(appendixMarkdown)
    expect(appendixTargets).toHaveLength(registryTargets.length)
    expect(new Set(appendixTargets)).toEqual(new Set(registryTargets))

    // The rendered page exposes the same targets.
    await openGuide(page)
    const rendered = await readStageSection(page, APPENDIX_A)
    expect(rendered.downloadTargets).toHaveLength(registryTargets.length)
    expect(new Set(rendered.downloadTargets)).toEqual(new Set(registryTargets))
  })
})
