"use client";

import Button from "./Button";
import { formatCount } from "./format";

// The table-card footer: a muted range on the left, outline paging on the
// right. Shared so the call tables page the same way everywhere.
export default function Pagination({
  page,
  pageSize,
  total,
  busy,
  onChange,
  noun = "calls",
}: {
  page: number;
  pageSize: number;
  total: number;
  busy: boolean;
  onChange: (page: number) => void;
  noun?: string;
}) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(page * pageSize, total);

  return (
    <div className="flex flex-wrap items-center justify-between gap-[12px] px-gutter py-[20px]">
      <p className="text-body text-muted">
        {formatCount(first)}–{formatCount(last)} of {formatCount(total)} {noun}
      </p>
      <div className="flex items-center gap-[12px]">
        <Button
          variant="outline"
          size="sm"
          onClick={() => onChange(page - 1)}
          disabled={busy || page <= 1}
        >
          Previous
        </Button>
        <span className="text-body text-muted">
          Page {page} of {totalPages}
        </span>
        <Button
          variant="outline"
          size="sm"
          onClick={() => onChange(page + 1)}
          disabled={busy || page >= totalPages}
        >
          Next
        </Button>
      </div>
    </div>
  );
}
