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
import Button from "./Button";

export type ConfirmOptions = {
  title: string;
  message?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
};

type ConfirmFn = (options: ConfirmOptions) => Promise<boolean>;

const ConfirmContext = createContext<ConfirmFn | null>(null);

// Awaitable, so calling code reads exactly like window.confirm:
//   if (!(await confirm({ title: "Delete agent?" }))) return;
export function useConfirm(): ConfirmFn {
  const confirm = useContext(ConfirmContext);
  if (!confirm) throw new Error("useConfirm must be used inside <ConfirmProvider>");
  return confirm;
}

export default function ConfirmProvider({ children }: { children: ReactNode }) {
  const [pending, setPending] = useState<ConfirmOptions | null>(null);
  const resolve = useRef<((answer: boolean) => void) | null>(null);

  const confirm = useCallback<ConfirmFn>((options) => {
    setPending(options);
    return new Promise<boolean>((r) => {
      resolve.current = r;
    });
  }, []);

  const settle = useCallback((answer: boolean) => {
    setPending(null);
    resolve.current?.(answer);
    resolve.current = null;
  }, []);

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      {pending && <ConfirmDialog options={pending} onSettle={settle} />}
    </ConfirmContext.Provider>
  );
}

const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

function ConfirmDialog({
  options,
  onSettle,
}: {
  options: ConfirmOptions;
  onSettle: (answer: boolean) => void;
}) {
  const { title, message, confirmLabel = "Confirm", cancelLabel = "Cancel", danger } = options;
  const dialogRef = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const messageId = useId();

  // Focus starts inside the dialog and returns where it came from on close.
  // A destructive dialog opens on Cancel, so Enter can't delete by reflex.
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    dialogRef.current?.querySelector<HTMLElement>("[data-autofocus]")?.focus();
    return () => previous?.focus();
  }, []);

  // Escape dismisses; Tab cycles within the dialog.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onSettle(false);
        return;
      }
      if (e.key !== "Tab") return;
      const nodes = dialogRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE);
      if (!nodes?.length) return;
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onSettle]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-inverse/40 px-4"
      onClick={() => onSettle(false)}
    >
      <div
        ref={dialogRef}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={message ? messageId : undefined}
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-[400px] rounded-card border border-line bg-elevated p-gutter"
      >
        <h2 id={titleId} className="text-h5 text-ink">
          {title}
        </h2>
        {message && (
          <p id={messageId} className="mt-[6px] text-body text-muted">
            {message}
          </p>
        )}
        <div className="mt-[20px] flex flex-wrap justify-end gap-[12px]">
          <Button
            type="button"
            variant="outline"
            size="sm"
            data-autofocus={danger ? "" : undefined}
            onClick={() => onSettle(false)}
          >
            {cancelLabel}
          </Button>
          <Button
            type="button"
            variant={danger ? "danger" : "primary"}
            size="sm"
            data-autofocus={danger ? undefined : ""}
            onClick={() => onSettle(true)}
          >
            {confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}
