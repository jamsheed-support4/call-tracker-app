import type { ReactNode } from "react";

// The white rounded surface the kit sets on the light-grey canvas. `tile` is
// the smaller 10px-radius counter card; `card` is the 12px-radius panel.
export default function Card({
  variant = "card",
  padded = false,
  className = "",
  children,
}: {
  variant?: "card" | "tile";
  padded?: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div
      className={`bg-surface ${variant === "tile" ? "rounded-tile" : "rounded-card"} ${
        padded ? "p-gutter" : ""
      } ${className}`}
    >
      {children}
    </div>
  );
}
