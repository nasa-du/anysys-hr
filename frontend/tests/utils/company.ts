import { expect, type Page } from "@playwright/test"

export const COMPANY_STORAGE_KEY = "basic-management.company_id"

/** Preselect a company for the basic-management company switcher. */
export async function setActiveCompany(
  page: Page,
  companyId: string,
): Promise<void> {
  await page.addInitScript(
    ([key, value]: [string, string]) => {
      window.localStorage.setItem(key, value)
    },
    [COMPANY_STORAGE_KEY, companyId],
  )
}

/** Switch the shared company selector to the company with this exact name. */
export async function switchCompany(page: Page, name: string): Promise<void> {
  const switcher = page.getByRole("combobox", { name: "切换公司" })
  await switcher.click()
  await page.getByRole("option", { name, exact: true }).click()
  await expect(switcher).toContainText(name)
}
