"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";

const DEFAULT_WIDTH = 240;

// Wraps a trigger (usually a Badge) in a button that shows `content` in a small
// panel. Hover or focus shows it; a click pins it until a click outside or
// Escape. The panel is fixed to the viewport so a table's horizontal scroll box
// can't clip it. (Was the Phone setup details panel on the Health page.)
export default function Tooltip({
  content,
  children,
  width = DEFAULT_WIDTH,
  label,
}: {
  content: ReactNode;
  children: ReactNode;
  width?: number;
  label?: string; // accessible name when the trigger's text isn't enough
}) {
  const id = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const [hovered, setHovered] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number; above: boolean } | null>(null);
  const open = hovered || pinned;

  const place = () => {
    const r = triggerRef.current?.getBoundingClientRect();
    if (!r) return;
    const above = r.bottom + 200 > window.innerHeight; // room for a five-row panel
    setPos({
      top: above ? r.top - 6 : r.bottom + 6,
      left: Math.max(8, Math.min(r.left, window.innerWidth - width - 8)),
      above,
    });
  };

  useEffect(() => {
    if (!open) return;
    const hide = () => {
      setHovered(false);
      setPinned(false);
    };
    const onPointerDown = (e: MouseEvent) => {
      if (!triggerRef.current?.contains(e.target as Node)) hide();
    };
    const onKeyDown = (e: KeyboardEvent) => e.key === "Escape" && hide();
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    // A fixed panel would drift away from its trigger on scroll; just close it.
    window.addEventListener("scroll", hide, true);
    window.addEventListener("resize", hide);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("scroll", hide, true);
      window.removeEventListener("resize", hide);
    };
  }, [open]);

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-label={label}
        aria-describedby={open ? id : undefined}
        aria-expanded={pinned}
        className="cursor-pointer rounded-control text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        onMouseEnter={() => {
          place();
          setHovered(true);
        }}
        onMouseLeave={() => setHovered(false)}
        onFocus={() => {
          place();
          setHovered(true);
        }}
        onBlur={() => {
          setHovered(false);
          setPinned(false);
        }}
        onClick={(e) => {
          e.stopPropagation(); // inside a clickable row: don't also toggle the row
          place();
          setPinned((p) => !p);
        }}
      >
        {children}
      </button>
      {open && pos && (
        <div
          id={id}
          role="tooltip"
          style={{ top: pos.top, left: pos.left, width }}
          className={`fixed z-40 rounded-card border border-line bg-elevated p-[12px] text-small text-ink shadow-popover ${
            pos.above ? "-translate-y-full" : ""
          }`}
        >
          {content}
        </div>
      )}
    </>
  );
}
