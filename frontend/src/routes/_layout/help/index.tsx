import { createFileRoute, redirect } from "@tanstack/react-router"

export const Route = createFileRoute("/_layout/help/")({
  beforeLoad: () => {
    throw redirect({ to: "/help/guide" })
  },
})
