import { createFileRoute, Outlet, redirect } from "@tanstack/react-router"

import { CompanySwitcher } from "@/components/BasicManagement/shared/CompanySwitcher"
import { Footer } from "@/components/Common/Footer"
import AppSidebar from "@/components/Sidebar/AppSidebar"
import {
  SidebarInset,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar"
import { CompanyProvider } from "@/contexts/CompanyContext"
import { isLoggedIn } from "@/hooks/useAuth"

export const Route = createFileRoute("/_layout")({
  component: Layout,
  beforeLoad: async () => {
    if (!isLoggedIn()) {
      throw redirect({
        to: "/login",
      })
    }
  },
})

function Layout() {
  return (
    <SidebarProvider>
      <CompanyProvider>
        <AppSidebar />
        <SidebarInset>
          <header
            data-app-header
            className="sticky top-0 z-10 flex h-16 shrink-0 items-center gap-2 border-b bg-background px-4"
          >
            <SidebarTrigger className="-ml-1 text-muted-foreground" />
            <div className="ml-auto">
              <CompanySwitcher />
            </div>
          </header>
          <main className="flex-1 p-6 md:p-8">
            <div className="mx-auto max-w-7xl">
              <Outlet />
            </div>
          </main>
          <Footer />
        </SidebarInset>
      </CompanyProvider>
    </SidebarProvider>
  )
}
