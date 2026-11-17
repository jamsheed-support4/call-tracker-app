"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

// Lets a page put live content in the top bar: a subtitle computed from its
// data and extra items left of the alerts bell. Pages that don't call
// usePageHeading keep the static title and subtitle from nav.ts.
export type PageHeading = { title?: string; subtitle?: ReactNode; actions?: ReactNode };

// Two contexts so a page that only sets the heading doesn't re-render when it changes.
const HeadingContext = createContext<PageHeading | null>(null);
const SetHeadingContext = createContext<(h: PageHeading | null) => void>(() => {});

export function PageHeadingProvider({ children }: { children: ReactNode }) {
  const [heading, setHeading] = useState<PageHeading | null>(null);
  return (
    <SetHeadingContext.Provider value={setHeading}>
      <HeadingContext.Provider value={heading}>{children}</HeadingContext.Provider>
    </SetHeadingContext.Provider>
  );
}

// For the top bar.
export function usePageHeadingOverride(): PageHeading | null {
  return useContext(HeadingContext);
}

// For a page: sets the heading on every render, clears it on unmount.
export function usePageHeading(heading: PageHeading) {
  const set = useContext(SetHeadingContext);
  useEffect(() => set(heading));
  useEffect(() => () => set(null), [set]);
}
