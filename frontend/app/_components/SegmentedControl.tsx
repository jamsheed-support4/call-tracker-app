"use client";

// The kit's "Tabs/Text" group: the active tab is a white 8px-radius chip with
// a hairline border; the rest are bare muted labels.
export type Segment<T extends string> = { value: T; label: string };

export default function SegmentedControl<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  className = "",
}: {
  options: readonly Segment<T>[];
  value: T | null;
  onChange: (value: T) => void;
  ariaLabel: string;
  className?: string;
}) {
  return (
    <div role="tablist" aria-label={ariaLabel} className={`flex items-center gap-[4px] ${className}`}>
      {options.map((o) => {
        const active = o.value === value;
        return (
          <button
            key={o.value}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(o.value)}
            className={`h-[40px] shrink-0 rounded-control px-[16px] text-body font-bold transition-colors ${
              active
                ? "border border-line bg-surface text-ink"
                : "border border-transparent text-muted hover:text-ink"
            }`}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}
