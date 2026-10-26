"use client";

import type { ReactNode } from "react";
import Button from "./Button";
import Icon, { type IconName } from "./Icon";

// Skeleton rows, so the table keeps its shape while the first page loads
// instead of collapsing to a one-line "Loading…".
export function LoadingRows({ columns, rows = 6 }: { columns: number; rows?: number }) {
  return (
    <tbody aria-busy="true">
      {Array.from({ length: rows }, (_, r) => (
        <tr key={r} className="border-b border-line-soft last:border-0">
          {Array.from({ length: columns }, (_, c) => (
            <td key={c} className="h-[64px] px-gutter py-[10px]">
              <div
                className="h-[10px] animate-pulse rounded-full bg-canvas"
                // Varying widths read as content rather than as a progress bar.
                style={{ width: `${c === 0 ? 70 : 45}%`, animationDelay: `${r * 80}ms` }}
              />
            </td>
          ))}
        </tr>
      ))}
    </tbody>
  );
}

// Shared frame for the empty and error states, so both sit the same way
// inside the table card. Exported for one-off panels like "Agent not found".
export function StatePanel({
  icon,
  title,
  children,
}: {
  icon: IconName;
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center px-gutter py-[64px] text-center">
      <span className="mb-[16px] flex size-[52px] items-center justify-center rounded-control bg-canvas text-muted">
        <Icon name={icon} size="lg" />
      </span>
      <p className="text-h5 text-ink">{title}</p>
      {children && <div className="mt-[6px] max-w-[380px] text-body text-muted">{children}</div>}
    </div>
  );
}

export function EmptyState({
  filtered,
  onClear,
}: {
  filtered: boolean;
  onClear?: () => void;
}) {
  return (
    <StatePanel icon="calls" title={filtered ? "No calls match these filters" : "No calls yet"}>
      {filtered ? (
        <>
          <p>Try a wider date range, a different direction, or clear the search.</p>
          {onClear && (
            <Button variant="outline" size="sm" className="mt-[16px]" onClick={onClear}>
              Clear filters
            </Button>
          )}
        </>
      ) : (
        <p>Calls appear here once an agent&apos;s phone syncs for the first time.</p>
      )}
    </StatePanel>
  );
}

export function ErrorState({
  message,
  onRetry,
  title = "Couldn't load calls",
}: {
  message: string;
  onRetry?: () => void;
  title?: string;
}) {
  return (
    <StatePanel icon="close" title={title}>
      <p className="text-danger-ink">{message}</p>
      {onRetry && (
        <Button variant="outline" size="sm" className="mt-[16px]" onClick={onRetry}>
          Try again
        </Button>
      )}
    </StatePanel>
  );
}
