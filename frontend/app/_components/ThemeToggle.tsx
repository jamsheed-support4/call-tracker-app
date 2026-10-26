"use client";

import { useTheme } from "next-themes";
import { useSyncExternalStore } from "react";
import Icon from "./Icon";

const noSubscribe = () => () => {}; // only ever changes from server to client

// Matches the other top-bar tiles. The icon depends on the stored theme, which
// isn't known while rendering on the server, so the glyph only appears after
// mount — the tile itself is always there, so the bar doesn't shift.
export default function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme();
  const mounted = useSyncExternalStore(
    noSubscribe,
    () => true,
    () => false
  );

  const dark = resolvedTheme === "dark";
  const label = dark ? "Switch to light theme" : "Switch to dark theme";

  return (
    <button
      onClick={() => setTheme(dark ? "light" : "dark")}
      title={mounted ? label : undefined}
      aria-label={label}
      className="flex size-[36px] items-center justify-center rounded-chip bg-subtle text-muted transition-colors hover:text-ink"
    >
      {mounted && <Icon name={dark ? "sun" : "moon"} size="sm" />}
    </button>
  );
}
