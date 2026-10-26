import type { ReactNode } from "react";

// The kit's tag: a 10%-over-white tint with a bold label. The label uses the
// darkened `-ink` token rather than the kit's full-strength colour, which is
// unreadable on its own tint (see globals.css).
const TONES = {
  primary: "bg-primary-tint text-primary-ink",
  success: "bg-success-tint text-success-ink",
  warning: "bg-warning-tint text-warning-ink",
  danger: "bg-danger-tint text-danger-ink",
  accent: "bg-accent-tint text-accent-ink",
  muted: "bg-muted-tint text-muted-ink",
} as const;

export type Tone = keyof typeof TONES;

export default function Badge({
  tone = "muted",
  className = "",
  children,
}: {
  tone?: Tone;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={`inline-block rounded-control px-[10px] py-[3px] text-small font-bold capitalize ${TONES[tone]} ${className}`}
    >
      {children}
    </span>
  );
}
