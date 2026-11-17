"use client";

import type { ReactNode, ThHTMLAttributes, TdHTMLAttributes } from "react";

// The kit's list widgets: a tinted header strip in 12px bold muted, then
// 14px rows on white with generous height and hairline dividers.

// `className` adds to (or, with `table-fixed`, replaces) the auto layout.
export function Table({ className = "", children }: { className?: string; children: ReactNode }) {
  return <table className={`w-full border-collapse text-body ${className.includes("table-fixed") ? "" : "table-auto"} ${className}`}>{children}</table>;
}

export function THead({ children }: { children: ReactNode }) {
  return (
    <thead className="bg-canvas">
      <tr className="text-left">{children}</tr>
    </thead>
  );
}

export function Th({ className = "", children, ...props }: ThHTMLAttributes<HTMLTableCellElement>) {
  return (
    <th
      {...props}
      className={`px-gutter py-[12px] text-small font-bold text-muted first:rounded-l-control last:rounded-r-control ${className}`}
    >
      {children}
    </th>
  );
}

export function TBody({ children }: { children: ReactNode }) {
  return <tbody>{children}</tbody>;
}

export function Tr({
  onClick,
  className = "",
  id,
  children,
}: {
  onClick?: () => void;
  className?: string;
  id?: string;
  children: ReactNode;
}) {
  return (
    <tr
      id={id}
      onClick={onClick}
      className={`border-b border-line-soft last:border-0 ${
        onClick ? "cursor-pointer hover:bg-canvas" : "hover:bg-canvas/60"
      } ${className}`}
    >
      {children}
    </tr>
  );
}

export function Td({ className = "", children, ...props }: TdHTMLAttributes<HTMLTableCellElement>) {
  return (
    <td {...props} className={`h-[64px] px-gutter py-[10px] align-middle ${className}`}>
      {children}
    </td>
  );
}

// A column header that sorts. The caret only shows on the active column.
export function SortableTh({
  label,
  active,
  direction,
  onSort,
}: {
  label: string;
  active: boolean;
  direction: "asc" | "desc";
  onSort: () => void;
}) {
  return (
    <Th aria-sort={active ? (direction === "asc" ? "ascending" : "descending") : "none"}>
      <button
        type="button"
        onClick={onSort}
        className={`inline-flex items-center gap-[4px] font-bold transition-colors hover:text-ink ${
          active ? "text-ink" : ""
        }`}
      >
        {label}
        <span aria-hidden="true" className={active ? "" : "opacity-0"}>
          {direction === "asc" ? "▲" : "▼"}
        </span>
      </button>
    </Th>
  );
}

// Two-line cell: a bold primary line over a muted secondary one.
export function Stacked({ primary, secondary }: { primary: ReactNode; secondary: ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="truncate font-bold text-ink">{primary}</div>
      <div className="truncate text-small text-muted">{secondary}</div>
    </div>
  );
}
