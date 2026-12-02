import GithubSlugger from "github-slugger"

const markdownModules = import.meta.glob("./*.md", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>

export const helpGuideMeta = {
  title: "操作指南",
  description:
    "按完整业务周期编排的操作路径：从新建公司到出工资报表，可以按阶段跳读，也可以打印随身查看。",
  updatedAt: "2026-12-02",
} as const

/** The single-page guide: every Markdown file joined in filename order. */
export const helpGuideMarkdown = Object.keys(markdownModules)
  .sort()
  .map((path) => markdownModules[path].trim())
  .join("\n\n")

export type HelpTocEntry = {
  id: string
  text: string
  level: 2 | 3
}

/** Strip the inline Markdown that `rehype-slug` would not include in a slug. */
function plainHeadingText(raw: string): string {
  return raw
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/<[^>]+>/g, "")
    .replace(/[`*_~]/g, "")
    .trim()
}

/**
 * Build the table of contents from `##` and `###` headings. This uses the same
 * `github-slugger` implementation as `rehype-slug`, so TOC links and rendered
 * heading ids always agree.
 */
export function buildHelpToc(markdown: string): HelpTocEntry[] {
  const slugger = new GithubSlugger()
  const entries: HelpTocEntry[] = []
  let inFence = false

  for (const line of markdown.split("\n")) {
    if (/^\s*(```|~~~)/.test(line)) {
      inFence = !inFence
      continue
    }
    if (inFence) continue

    const match = /^(#{2,3})\s+(.+?)\s*#*\s*$/.exec(line)
    if (!match) continue

    const text = plainHeadingText(match[2])
    if (!text) continue

    entries.push({
      id: slugger.slug(text),
      text,
      level: match[1].length as 2 | 3,
    })
  }

  return entries
}
