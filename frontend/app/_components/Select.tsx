"use client";

import { useId } from "react";
import * as RadixSelect from "@radix-ui/react-select";
import { fieldShellClass, type FieldVariant } from "./Field";
import Icon, { type IconName } from "./Icon";
import { usePopoverPanel } from "./Popover";

export type SelectOption = { value: string; label: string };

// A styled stand-in for <select>, built on Radix Select (keyboard, type-ahead and
// listbox ARIA come from there). The trigger matches Field; the list opens below
// it at the same width. Inside a Popover the list portals into the panel, so
// picking an option doesn't count as an outside click and Escape closes the list
// before the popover.
export default function Select({
  value,
  onChange,
  options,
  label,
  ariaLabel,
  icon,
  variant = "underline",
  className = "",
}: {
  value: string;
  onChange: (value: string) => void;
  options: SelectOption[];
  label?: string;
  ariaLabel?: string;
  icon?: IconName;
  variant?: FieldVariant;
  className?: string;
}) {
  const labelId = useId();
  const panel = usePopoverPanel();

  return (
    <div className={`flex flex-col justify-end ${className}`}>
      {label && (
        <span id={labelId} className="text-small text-muted">
          {label}
        </span>
      )}
      <RadixSelect.Root value={value} onValueChange={onChange}>
        <RadixSelect.Trigger
          aria-labelledby={label ? labelId : undefined}
          aria-label={label ? undefined : ariaLabel}
          className={`group flex w-full cursor-pointer items-center gap-[10px] text-left outline-none transition-colors focus-visible:border-primary data-[state=open]:border-primary ${fieldShellClass[variant]}`}
        >
          {icon && (
            <span className="shrink-0 text-muted group-focus-visible:text-primary group-data-[state=open]:text-primary">
              <Icon name={icon} size="md" />
            </span>
          )}
          <span className="flex h-[40px] min-w-0 flex-1 items-center text-body font-bold text-ink">
            <span className="truncate">
              <RadixSelect.Value />
            </span>
          </span>
          <RadixSelect.Icon className="shrink-0 text-muted transition-transform group-data-[state=open]:rotate-180">
            <Icon name="chevronDown" size="sm" />
          </RadixSelect.Icon>
        </RadixSelect.Trigger>

        <RadixSelect.Portal container={panel ?? undefined}>
          <RadixSelect.Content
            position="popper"
            side="bottom"
            align="start"
            sideOffset={6}
            collisionPadding={8}
            className="z-50 max-h-[min(280px,var(--radix-select-content-available-height))] w-[var(--radix-select-trigger-width)] min-w-[160px] overflow-hidden rounded-card border border-line bg-elevated shadow-popover"
          >
            <RadixSelect.ScrollUpButton className="flex h-[24px] cursor-default items-center justify-center text-muted">
              <Icon name="chevronDown" size="sm" className="rotate-180" />
            </RadixSelect.ScrollUpButton>
            <RadixSelect.Viewport className="p-[4px]">
              {options.map((o) => (
                <RadixSelect.Item
                  key={o.value}
                  value={o.value}
                  className="relative flex min-h-[36px] cursor-pointer select-none items-center rounded-control py-[6px] pl-[12px] pr-[34px] text-body text-ink outline-none data-[highlighted]:bg-primary-tint data-[state=checked]:font-bold data-[state=checked]:text-primary-ink"
                >
                  <RadixSelect.ItemText>{o.label}</RadixSelect.ItemText>
                  <RadixSelect.ItemIndicator className="absolute right-[10px] flex items-center">
                    <Icon name="check" size="sm" />
                  </RadixSelect.ItemIndicator>
                </RadixSelect.Item>
              ))}
            </RadixSelect.Viewport>
            <RadixSelect.ScrollDownButton className="flex h-[24px] cursor-default items-center justify-center text-muted">
              <Icon name="chevronDown" size="sm" />
            </RadixSelect.ScrollDownButton>
          </RadixSelect.Content>
        </RadixSelect.Portal>
      </RadixSelect.Root>
    </div>
  );
}
