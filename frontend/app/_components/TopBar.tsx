"use client";

import { usePathname, useRouter } from "next/navigation";
import { clearToken } from "@/lib/api";
import AlertsBell from "./AlertsBell";
import ChangePasswordButton from "./ChangePasswordButton";
import Icon from "./Icon";
import { usePageHeadingOverride } from "./PageHeading";
import ThemeToggle from "./ThemeToggle";
import { pageHeading } from "./nav";

// "Navigation Web / Top Bar": 84px tall, page title on the left, 36px
// icon tiles on the right.
export default function TopBar() {
  const pathname = usePathname();
  const router = useRouter();
  const fallback = pageHeading(pathname);
  // A page can replace the static heading with live content (usePageHeading).
  const override = usePageHeadingOverride();
  const title = override?.title ?? fallback.title;
  const subtitle = override?.subtitle ?? fallback.subtitle;

  return (
    <header className="flex h-topbar shrink-0 items-center justify-between px-gutter">
      <div className="min-w-0 pr-[12px]">
        <h1 className="truncate text-h3 text-ink">{title}</h1>
        {subtitle && <p className="truncate text-small text-muted">{subtitle}</p>}
      </div>

      <div className="flex shrink-0 items-center gap-[6px]">
        {override?.actions}
        <AlertsBell />
        <ThemeToggle />
        <ChangePasswordButton />
        <button
          onClick={() => {
            clearToken();
            router.push("/login");
          }}
          title="Sign out"
          aria-label="Sign out"
          className="flex size-[36px] items-center justify-center rounded-chip bg-subtle text-muted transition-colors hover:text-ink"
        >
          <Icon name="signOut" size="sm" />
        </button>
      </div>
    </header>
  );
}
