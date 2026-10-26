"use client";

import type { ReactNode } from "react";
import Icon, { type IconName } from "./Icon";

// Styling for the control that sits inside a Field. The kit's inputs have no
// box of their own — the Field draws the rule, the control is transparent.
export const fieldControlClass =
  "h-[40px] w-full min-w-0 bg-transparent text-body font-bold text-ink outline-none placeholder:font-normal placeholder:text-muted";

// "Forms / Input": an optional muted label above, an optional 18px icon on the
// left, and a 1px bottom rule that turns primary on focus.
export default function Field({
  label,
  icon,
  trailing,
  className = "",
  children,
}: {
  label?: string;
  icon?: IconName;
  trailing?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <label className={`group flex flex-col justify-end ${className}`}>
      {label && <span className="text-small text-muted">{label}</span>}
      <span className="flex items-center gap-[10px] border-b border-line transition-colors focus-within:border-primary">
        {icon && (
          <span className="shrink-0 text-muted group-focus-within:text-primary">
            <Icon name={icon} size="md" />
          </span>
        )}
        {children}
        {trailing && <span className="shrink-0 text-muted">{trailing}</span>}
      </span>
    </label>
  );
}
