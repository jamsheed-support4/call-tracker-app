"use client";

import type { Agent } from "@/lib/api";
import Button from "./Button";
import Field, { fieldControlClass } from "./Field";
import Icon from "./Icon";
import Popover from "./Popover";

export type SortBy = "started_at" | "duration_sec";
export type SortDir = "asc" | "desc";

const SORT_FIELDS: { value: SortBy; label: string }[] = [
  { value: "started_at", label: "Time" },
  { value: "duration_sec", label: "Duration" },
];

// Same desc/asc underneath; the wording follows whichever field is selected.
const SORT_DIRECTIONS: Record<SortBy, { value: SortDir; label: string }[]> = {
  started_at: [
    { value: "desc", label: "Newest first" },
    { value: "asc", label: "Oldest first" },
  ],
  duration_sec: [
    { value: "desc", label: "Longest first" },
    { value: "asc", label: "Shortest first" },
  ],
};

// The toolbar's overflow for sorting and secondary filters. Each new filter is
// another row in the Filter section plus one more term in the `activeCount` the
// caller passes; sorting is always set, so it never counts toward the badge.
export default function FilterMenu({
  agents,
  agentId,
  activeCount,
  onAgentChange,
  sortBy,
  sortDir,
  onSortFieldChange,
  onSortDirChange,
  filtersActive,
  onClearFilters,
}: {
  agents: Agent[];
  agentId: string;
  activeCount: number;
  onAgentChange: (agentId: string) => void;
  sortBy: SortBy;
  sortDir: SortDir;
  onSortFieldChange: (sortBy: SortBy) => void;
  onSortDirChange: (sortDir: SortDir) => void;
  filtersActive: boolean;
  onClearFilters: () => void;
}) {
  return (
    <Popover
      ariaLabel="Sort and filters"
      align="end"
      trigger={(props, open) => (
        <Button
          {...props}
          type="button"
          variant="subtle"
          size="sm"
          className={`relative ${open ? "border-primary" : ""}`}
          aria-label={activeCount > 0 ? `Filters, ${activeCount} active` : "Filters"}
        >
          <Icon name="settings" size="sm" />
          Filters
          {activeCount > 0 && (
            <span
              aria-hidden="true"
              className="absolute -right-[6px] -top-[6px] flex size-[18px] items-center justify-center rounded-full bg-primary-button text-[11px] font-bold leading-none text-white"
            >
              {activeCount}
            </span>
          )}
        </Button>
      )}
    >
      <div className="flex flex-col gap-[12px]">
        <SectionLabel>Sort</SectionLabel>

        <Field label="By" trailing={<Icon name="chevronDown" size="sm" />}>
          <select
            value={sortBy}
            onChange={(e) => onSortFieldChange(e.target.value as SortBy)}
            className={`${fieldControlClass} cursor-pointer appearance-none`}
          >
            {SORT_FIELDS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </Field>

        <Field label="Order" trailing={<Icon name="chevronDown" size="sm" />}>
          <select
            value={sortDir}
            onChange={(e) => onSortDirChange(e.target.value as SortDir)}
            className={`${fieldControlClass} cursor-pointer appearance-none`}
          >
            {SORT_DIRECTIONS[sortBy].map((d) => (
              <option key={d.value} value={d.value}>
                {d.label}
              </option>
            ))}
          </select>
        </Field>

        <hr className="border-line" />

        <SectionLabel>Filter</SectionLabel>

        <Field label="Agent" trailing={<Icon name="chevronDown" size="sm" />}>
          <select
            value={agentId}
            onChange={(e) => onAgentChange(e.target.value)}
            className={`${fieldControlClass} cursor-pointer appearance-none`}
          >
            <option value="all">All agents</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </Field>

        <Button
          type="button"
          variant="outline"
          size="sm"
          className="mt-[4px] w-full"
          disabled={!filtersActive}
          onClick={onClearFilters}
        >
          Clear filters
        </Button>
      </div>
    </Popover>
  );
}

function SectionLabel({ children }: { children: React.ReactNode }) {
  return (
    <p className="text-small font-bold uppercase tracking-wide text-muted">{children}</p>
  );
}
