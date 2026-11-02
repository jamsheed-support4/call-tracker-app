"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";

// Panel content closes the popover through context rather than a render prop,
// so nothing ref-bound is handed out during render.
const CloseContext = createContext<() => void>(() => {});

export function usePopoverClose() {
  return useContext(CloseContext);
}

// The open panel, so floating children (a Select's list) can portal into it and
// stay "inside" for the outside-click and focus-leave checks. Null outside a popover.
const PanelContext = createContext<HTMLElement | null>(null);

export function usePopoverPanel() {
  return useContext(PanelContext);
}

const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

// Props the caller spreads onto its own trigger element, so the trigger stays
// whatever the call site wants (a Button, an icon tile) while Popover keeps the
// aria wiring.
export type PopoverTriggerProps = {
  onClick: () => void;
  "aria-haspopup": "dialog";
  "aria-expanded": boolean;
  "aria-controls": string | undefined;
};

// A small anchored dialog. Closes on outside click, on Escape (returning focus
// to the trigger) and when focus leaves the panel — a lighter alternative to a
// full focus trap, which suits a popover you can tab straight out of.
export default function Popover({
  ariaLabel,
  align = "start",
  width = "w-[280px]",
  trigger,
  children,
}: {
  ariaLabel: string;
  align?: "start" | "end";
  width?: string;
  trigger: (props: PopoverTriggerProps, open: boolean) => ReactNode;
  children: ReactNode;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  // State, not just the ref, so children re-render once the panel exists.
  const [panel, setPanel] = useState<HTMLDivElement | null>(null);
  // Stable, so React doesn't detach and reattach it (and set state) every render.
  const setPanelRef = useCallback((el: HTMLDivElement | null) => {
    panelRef.current = el;
    setPanel(el);
  }, []);

  // The trigger is the first button inside the root, so it can be refocused
  // without threading a ref through the caller's element. Stable, so the panel
  // never touches a ref during render.
  const close = useCallback(() => {
    setOpen(false);
    rootRef.current?.querySelector("button")?.focus();
  }, []);

  useEffect(() => {
    if (!open) return;

    const onPointerDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      // A nested layer (an open Select list) that already used this Escape
      // marks it handled; the next Escape reaches the popover.
      if (e.key !== "Escape" || e.defaultPrevented) return;
      e.stopPropagation();
      close();
    };

    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, close]);

  // Move focus into the panel so the keyboard lands where the eye does.
  useEffect(() => {
    if (!open) return;
    panelRef.current?.querySelector<HTMLElement>(FOCUSABLE)?.focus();
  }, [open]);

  return (
    <div
      ref={rootRef}
      className="relative"
      // Tabbing past the last control in the panel dismisses it.
      onBlur={(e) => {
        if (!rootRef.current?.contains(e.relatedTarget as Node | null)) setOpen(false);
      }}
    >
      {trigger(
        {
          onClick: () => setOpen((o) => !o),
          "aria-haspopup": "dialog",
          "aria-expanded": open,
          "aria-controls": open ? id : undefined,
        },
        open
      )}

      {open && (
        <div
          ref={setPanelRef}
          id={id}
          role="dialog"
          aria-label={ariaLabel}
          className={`absolute top-[calc(100%+6px)] z-40 ${
            align === "end" ? "right-0" : "left-0"
          } ${width} rounded-card border border-line bg-elevated p-[12px]`}
        >
          <CloseContext.Provider value={close}>
            <PanelContext.Provider value={panel}>{children}</PanelContext.Provider>
          </CloseContext.Provider>
        </div>
      )}
    </div>
  );
}
