import type { ButtonHTMLAttributes } from "react";

// "Buttons / Plain" from the kit: solid primary, white-with-primary-border
// outline, and a borderless variant for low-emphasis actions.
const VARIANTS = {
  primary: "bg-primary-button text-white hover:bg-primary-button-hover disabled:hover:bg-primary-button",
  outline: "bg-surface text-ink border border-primary hover:bg-primary-tint",
  ghost: "bg-transparent text-muted hover:bg-canvas hover:text-ink",
  // Destructive confirmation, e.g. deleting an agent.
  danger: "bg-danger-solid text-white hover:bg-danger-solid-hover disabled:hover:bg-danger-solid",
  // Neutral bordered control, for the toolbar's popover triggers.
  subtle: "bg-surface text-ink border border-line hover:bg-canvas",
} as const;

// The kit draws plain buttons at 46px and the tab-sized controls at 40px.
const SIZES = {
  md: "h-[46px] px-[22px]",
  sm: "h-[40px] px-[16px]",
} as const;

export default function Button({
  variant = "primary",
  size = "md",
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: keyof typeof VARIANTS;
  size?: keyof typeof SIZES;
}) {
  return (
    <button
      {...props}
      className={`inline-flex shrink-0 items-center justify-center gap-[8px] rounded-control text-body font-bold transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${VARIANTS[variant]} ${SIZES[size]} ${className}`}
    />
  );
}
