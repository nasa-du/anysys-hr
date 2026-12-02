import { Link } from "@tanstack/react-router"
import {
  type ComponentPropsWithoutRef,
  type MouseEvent,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react"
import ReactMarkdown, {
  type Components,
  defaultUrlTransform,
} from "react-markdown"
import rehypeRaw from "rehype-raw"
import rehypeSlug from "rehype-slug"
import remarkGfm from "remark-gfm"
import { toast } from "sonner"

import {
  buildHelpToc,
  type HelpTocEntry,
  helpGuideMarkdown,
  helpGuideMeta,
} from "@/content/help"
import { resolveHelpTemplate } from "@/content/help/downloads"
import { useCompany } from "@/contexts/CompanyContext"
import { downloadImportTemplate } from "@/lib/import-template-download"
import "./help-guide.css"

type MarkdownAnchorProps = ComponentPropsWithoutRef<"a"> & {
  node?: unknown
}

/**
 * Markdown links follow the guide's four link kinds:
 * `download:` templates, in-app paths, in-page anchors, and external links.
 */
function HelpLink(props: MarkdownAnchorProps) {
  const { href, children, onClick, node: _node, ...rest } = props
  const { selectedCompanyId } = useCompany()
  const [downloading, setDownloading] = useState(false)
  void _node

  if (!href) {
    return <a {...rest}>{children}</a>
  }

  if (href.startsWith("download:")) {
    const target = href.slice("download:".length)
    const template = resolveHelpTemplate(target)

    const handleDownload = async (event: MouseEvent<HTMLAnchorElement>) => {
      event.preventDefault()
      onClick?.(event)

      if (!template) {
        toast.error("无法下载模板", {
          description: `操作指南中的下载链接无效：${target}。请联系管理员。`,
        })
        return
      }
      if (downloading) return

      setDownloading(true)
      try {
        await downloadImportTemplate(template, selectedCompanyId)
      } catch (error) {
        toast.error("下载失败", {
          description: error instanceof Error ? error.message : "请稍后重试。",
        })
      } finally {
        setDownloading(false)
      }
    }

    return (
      <a
        {...rest}
        href={href}
        onClick={handleDownload}
        aria-busy={downloading || undefined}
        data-download-target={target}
        data-download-template={template ? "known" : "unknown"}
      >
        {children}
      </a>
    )
  }

  if (href.startsWith("/")) {
    return (
      <Link {...rest} to={href as never} onClick={onClick}>
        {children}
      </Link>
    )
  }

  if (href.startsWith("#")) {
    return (
      <a {...rest} href={href} onClick={onClick}>
        {children}
      </a>
    )
  }

  return (
    <a {...rest} href={href} onClick={onClick} target="_blank" rel="noreferrer">
      {children}
    </a>
  )
}

const MARKDOWN_COMPONENTS: Components = { a: HelpLink }

/** Keep the guide's local `download:` scheme instead of sanitizing it away. */
function transformGuideUrl(url: string): string {
  return url.startsWith("download:") ? url : defaultUrlTransform(url)
}

function HelpToc({
  entries,
  activeId,
  onSelect,
}: {
  entries: HelpTocEntry[]
  activeId: string | null
  onSelect: (id: string) => void
}) {
  return (
    <nav aria-label="本页目录">
      <ol className="help-toc-list">
        {entries.map((entry) => (
          <li
            key={entry.id}
            className={
              entry.level === 3
                ? "help-toc-item help-toc-item-nested"
                : "help-toc-item"
            }
          >
            <a
              className="help-toc-link"
              href={`#${entry.id}`}
              aria-current={activeId === entry.id ? "location" : undefined}
              onClick={() => onSelect(entry.id)}
            >
              {entry.text}
            </a>
          </li>
        ))}
      </ol>
    </nav>
  )
}

export function HelpGuidePage() {
  const entries = useMemo(() => buildHelpToc(helpGuideMarkdown), [])
  const [activeId, setActiveId] = useState<string | null>(
    entries[0]?.id ?? null,
  )
  const contentRef = useRef<HTMLElement>(null)

  useEffect(() => {
    const container = contentRef.current
    if (!container) return

    const headings = Array.from(
      container.querySelectorAll<HTMLElement>("h2[id], h3[id]"),
    )
    if (headings.length === 0) return

    const visible = new Set<string>()
    const observer = new IntersectionObserver(
      (observed) => {
        for (const entry of observed) {
          if (entry.isIntersecting) visible.add(entry.target.id)
          else visible.delete(entry.target.id)
        }
        const firstVisible = headings.find((heading) => visible.has(heading.id))
        if (firstVisible) setActiveId(firstVisible.id)
      },
      { rootMargin: "-96px 0px -60% 0px", threshold: 0 },
    )

    for (const heading of headings) observer.observe(heading)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const root = document.documentElement
    root.classList.add("help-guide-page")

    let expandedForPrint = false
    let closedDetails: HTMLDetailsElement[] = []

    const expandDetails = () => {
      if (expandedForPrint) return
      expandedForPrint = true
      const details = contentRef.current?.querySelectorAll("details") ?? []
      closedDetails = Array.from(details).filter((item) => !item.open)
      for (const item of closedDetails) item.open = true
    }

    const restoreDetails = () => {
      if (!expandedForPrint) return
      expandedForPrint = false
      for (const item of closedDetails) item.open = false
      closedDetails = []
    }

    const printMedia = window.matchMedia("print")
    const handlePrintMediaChange = (event: MediaQueryListEvent) => {
      if (event.matches) expandDetails()
      else restoreDetails()
    }

    window.addEventListener("beforeprint", expandDetails)
    window.addEventListener("afterprint", restoreDetails)
    printMedia.addEventListener("change", handlePrintMediaChange)

    return () => {
      restoreDetails()
      root.classList.remove("help-guide-page")
      window.removeEventListener("beforeprint", expandDetails)
      window.removeEventListener("afterprint", restoreDetails)
      printMedia.removeEventListener("change", handlePrintMediaChange)
    }
  }, [])

  return (
    <div className="help-guide">
      <header className="help-page-header">
        <h1 className="help-title">{helpGuideMeta.title}</h1>
        <p className="help-description">{helpGuideMeta.description}</p>
      </header>

      <div className="help-layout">
        <div className="help-toc-desktop">
          <p className="help-toc-title">本页目录</p>
          <HelpToc
            entries={entries}
            activeId={activeId}
            onSelect={setActiveId}
          />
        </div>

        <details className="help-toc-mobile">
          <summary>本页目录</summary>
          <HelpToc
            entries={entries}
            activeId={activeId}
            onSelect={setActiveId}
          />
        </details>

        <article ref={contentRef} className="help-content">
          <ReactMarkdown
            remarkPlugins={[remarkGfm]}
            rehypePlugins={[rehypeRaw, rehypeSlug]}
            components={MARKDOWN_COMPONENTS}
            urlTransform={transformGuideUrl}
          >
            {helpGuideMarkdown}
          </ReactMarkdown>
          <p className="help-updated">最后更新：{helpGuideMeta.updatedAt}</p>
        </article>
      </div>
    </div>
  )
}
