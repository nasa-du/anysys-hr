import { createFileRoute } from "@tanstack/react-router"

import { HelpGuidePage } from "@/components/Help/HelpGuidePage"

export const Route = createFileRoute("/_layout/help/guide")({
  component: HelpGuidePage,
  head: () => ({ meta: [{ title: "操作指南 - AnySys" }] }),
})
