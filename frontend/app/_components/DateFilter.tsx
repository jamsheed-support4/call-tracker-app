"use client";

import { useState } from "react";
import Button from "./Button";
import Field, { fieldControlClass } from "./Field";
import Icon from "./Icon";
import Popover, { usePopoverClose } from "./Popover";
import { shortDay } from "./format";

export type Preset = "today" | "week" | "month" | "all";

const PRESETS: { value: Preset; label: string }[] = [
  { value: "today", label: "Today" },
  { value: "week", label: "This week" },
  { value: "month", label: "This month" },
  { value: "all", label: "All time" },
];

// What the trigger reads. `preset` is null only for a hand-picked range, so
// that case falls through to the dates themselves.
export function dateLabel(preset: Preset | null, fromDate: string, toDate: string): string {
  const named = PRESETS.find((p) => p.value === preset);
  if (named) return named.label;
  if (fromDate && toDate) return `${shortDay(fromDate)} – ${shortDay(toDate)}`;
  if (fromDate) return `From ${shortDay(fromDate)}`;
  if (toDate) return `Until ${shortDay(toDate)}`;
  return "All time";
}

export default function DateFilter({
  preset,
  fromDate,
  toDate,
  onSelectPreset,
  onApplyCustom,
}: {
  preset: Preset | null;
  fromDate: string;
  toDate: string;
  onSelectPreset: (preset: Preset) => void;
  onApplyCustom: (from: string, to: string) => void;
}) {
  return (
    <Popover
      ariaLabel="Date range"
      trigger={(props, open) => (
        <Button
          {...props}
          type="button"
          variant="subtle"
          size="sm"
          className={open ? "border-primary" : ""}
        >
          <Icon name="calendar" size="sm" />
          {dateLabel(preset, fromDate, toDate)}
          <Icon name="chevronDown" size="sm" />
        </Button>
      )}
    >
      {/* Mounted fresh on each open, so the draft dates start from the
          range that's currently applied. */}
      <DatePanel
        preset={preset}
        fromDate={fromDate}
        toDate={toDate}
        onSelectPreset={onSelectPreset}
        onApplyCustom={onApplyCustom}
      />
    </Popover>
  );
}

function DatePanel({
  preset,
  fromDate,
  toDate,
  onSelectPreset,
  onApplyCustom,
}: {
  preset: Preset | null;
  fromDate: string;
  toDate: string;
  onSelectPreset: (preset: Preset) => void;
  onApplyCustom: (from: string, to: string) => void;
}) {
  const close = usePopoverClose();
  const custom = preset === null;
  const [showCustom, setShowCustom] = useState(custom);
  const [draftFrom, setDraftFrom] = useState(fromDate);
  const [draftTo, setDraftTo] = useState(toDate);

  return (
    <div>
      <ul role="list">
        {PRESETS.map((p) => (
          <li key={p.value}>
            <PanelRow
              selected={preset === p.value}
              onClick={() => {
                onSelectPreset(p.value);
                close();
              }}
            >
              {p.label}
            </PanelRow>
          </li>
        ))}
        <li>
          <PanelRow selected={custom} onClick={() => setShowCustom((v) => !v)}>
            Custom range
          </PanelRow>
        </li>
      </ul>

      {showCustom && (
        <div className="mt-[10px] border-t border-line pt-[12px]">
          <div className="flex flex-col gap-[12px]">
            <Field label="From">
              <input
                type="date"
                value={draftFrom}
                max={draftTo || undefined}
                onChange={(e) => setDraftFrom(e.target.value)}
                className={fieldControlClass}
              />
            </Field>
            <Field label="To">
              <input
                type="date"
                value={draftTo}
                min={draftFrom || undefined}
                onChange={(e) => setDraftTo(e.target.value)}
                className={fieldControlClass}
              />
            </Field>
          </div>
          <Button
            type="button"
            size="sm"
            className="mt-[12px] w-full"
            disabled={!draftFrom && !draftTo}
            onClick={() => {
              onApplyCustom(draftFrom, draftTo);
              close();
            }}
          >
            Apply range
          </Button>
        </div>
      )}
    </div>
  );
}

function PanelRow({
  selected,
  onClick,
  children,
}: {
  selected: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={selected ? "true" : undefined}
      className={`flex w-full items-center justify-between rounded-control px-[12px] py-[8px] text-left text-body transition-colors ${
        selected ? "bg-primary-tint font-bold text-primary-ink" : "text-ink hover:bg-canvas"
      }`}
    >
      {children}
      {selected && <Icon name="check" size="sm" />}
    </button>
  );
}
