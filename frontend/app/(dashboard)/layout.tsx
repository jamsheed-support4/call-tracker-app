import type { ReactNode } from "react";
import Sidebar from "@/app/_components/Sidebar";
import TopBar from "@/app/_components/TopBar";

// The admin shell: icon rail + top bar around the light-grey canvas.
// /login sits outside this group, so it keeps its bare centred card.
export default function DashboardLayout({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen bg-canvas text-ink">
      <Sidebar />
      <div className="flex min-h-screen flex-col pl-rail">
        <TopBar />
        <main className="flex-1 px-gutter pb-gutter">{children}</main>
      </div>
    </div>
  );
}
