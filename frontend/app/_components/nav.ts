import type { IconName } from "./Icon";

export type NavItem = {
  href: string;
  label: string;
  icon: IconName;
  subtitle: string;
};

// The sidebar rail, top to bottom.
export const NAV_ITEMS: NavItem[] = [
  { href: "/", label: "Dashboard", icon: "dashboard", subtitle: "Call activity at a glance" },
  { href: "/calls", label: "Calls", icon: "calls", subtitle: "Sales team call activity" },
  {
    href: "/missed",
    label: "Missed calls",
    icon: "missed",
    subtitle: "Whether missed calls were called back, and how fast",
  },
  { href: "/agents", label: "Agents", icon: "agents", subtitle: "Manage sales team accounts" },
  {
    href: "/health",
    label: "Health",
    icon: "health",
    subtitle: "Who's online, offline history, recording gaps and phone setup",
  },
  { href: "/alerts", label: "Alerts", icon: "bell", subtitle: "Offline and never-synced agents" },
];

// "/" only matches itself; every other item also owns its sub-routes, so
// /agents/<id> keeps the Agents rail item lit.
export function isActive(href: string, pathname: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

// What the top bar shows for the current route.
export function pageHeading(pathname: string): { title: string; subtitle: string } {
  // A drill-down into one agent is titled for the agent, not the list.
  if (pathname.startsWith("/agents/")) return { title: "Agent", subtitle: "" };
  const item = NAV_ITEMS.find((i) => isActive(i.href, pathname));
  return { title: item?.label ?? "Dialync", subtitle: item?.subtitle ?? "" };
}
