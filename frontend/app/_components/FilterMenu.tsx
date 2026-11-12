"use client";

import type { Agent, Channel } from "@/lib/api";
import Button from "./Button";
import Icon from "./Icon";
import Popover from "./Popover";
import Select from "./Select";

export type SortBy = "started_at" | "duration_sec";
export type SortDir = "asc" | "desc";
export type ChannelFilter = "all" | Channel;

const CHANNEL_OPTIONS: { value: ChannelFilter; label: string }[] = [
  { value: "all", label: "All channels" },
  { value: "phone", label: "Phone" },
  { value: "whatsapp", label: "WhatsApp" },
];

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
  channel,
  onChannelChange,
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
  channel: ChannelFilter;
  onChannelChange: (channel: ChannelFilter) => void;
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

        <Select
          label="By"
          value={sortBy}
          onChange={(v) => onSortFieldChange(v as SortBy)}
          options={SORT_FIELDS}
        />

        <Select
          label="Order"
          value={sortDir}
          onChange={(v) => onSortDirChange(v as SortDir)}
          options={SORT_DIRECTIONS[sortBy]}
        />

        <hr className="border-line" />

        <SectionLabel>Filter</SectionLabel>

        <Select
          label="Agent"
          value={agentId}
          onChange={onAgentChange}
          options={[
            { value: "all", label: "All agents" },
            ...agents.map((a) => ({ value: String(a.id), label: a.name })),
          ]}
        />

        <Select
          label="Channel"
          value={channel}
          onChange={(v) => onChannelChange(v as ChannelFilter)}
          options={CHANNEL_OPTIONS}
        />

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
