"use client";

import Image from "next/image";
import Link from "next/link";
import { usePathname } from "next/navigation";
import Icon from "./Icon";
import { NAV_ITEMS, isActive } from "./nav";

// Icon-only rail, 84px wide, matching "Navigation Web / Icons" in the kit:
// 64px-tall items, the active one carrying a 48px primary-tint tile and a
// 2px primary bar on the right edge.
export default function Sidebar() {
  const pathname = usePathname();

  return (
    <nav
      aria-label="Main"
      className="fixed inset-y-0 left-0 z-30 flex w-rail flex-col items-center border-r border-line bg-surface"
    >
      <Link
        href="/"
        aria-label="Dialync home"
        className="mt-[26px] flex size-[30px] items-center justify-center"
      >
        <Image src="/logo-mark.png" alt="Dialync" width={30} height={30} priority />
      </Link>

      <ul className="mt-[20px] w-full">
        {NAV_ITEMS.map((item) => {
          const active = isActive(item.href, pathname);
          return (
            <li key={item.href} className="relative">
              <Link
                href={item.href}
                aria-label={item.label}
                aria-current={active ? "page" : undefined}
                title={item.label}
                className="group relative flex h-[64px] items-center justify-center"
              >
                <span
                  className={`flex size-[48px] items-center justify-center rounded-[4px] transition-colors ${
                    active
                      ? "bg-primary-tint text-primary"
                      : "text-muted group-hover:bg-canvas group-hover:text-ink"
                  }`}
                >
                  <Icon name={item.icon} size="lg" />
                </span>
                {active && (
                  <span
                    aria-hidden="true"
                    className="absolute right-0 top-1/2 h-[48px] w-[2px] -translate-y-1/2 rounded-[1px] bg-primary"
                  />
                )}
                {/* Label on hover, since the rail itself is icon-only. */}
                <span className="pointer-events-none absolute left-full z-40 ml-2 whitespace-nowrap rounded-chip bg-inverse px-2 py-1 text-small text-on-inverse opacity-0 transition-opacity group-hover:opacity-100">
                  {item.label}
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
