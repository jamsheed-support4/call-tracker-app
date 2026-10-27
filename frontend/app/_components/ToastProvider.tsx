"use client";

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import Icon from "./Icon";

type Tone = "success" | "error";
type Toast = { id: number; tone: Tone; message: string };

export type ToastApi = {
  success: (message: string) => void;
  error: (message: string) => void;
};

const ToastContext = createContext<ToastApi | null>(null);

export function useToast(): ToastApi {
  const api = useContext(ToastContext);
  if (!api) throw new Error("useToast must be used inside <ToastProvider>");
  return api;
}

// Errors linger longer — they're more likely to need reading twice.
const DURATION: Record<Tone, number> = { success: 4000, error: 6000 };

export default function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(0);
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());

  const dismiss = useCallback((id: number) => {
    const timer = timers.current.get(id);
    if (timer) {
      clearTimeout(timer);
      timers.current.delete(id);
    }
    setToasts((list) => list.filter((t) => t.id !== id));
  }, []);

  const push = useCallback(
    (tone: Tone, message: string) => {
      const id = nextId.current++;
      setToasts((list) => [...list, { id, tone, message }]);
      timers.current.set(
        id,
        setTimeout(() => dismiss(id), DURATION[tone])
      );
    },
    [dismiss]
  );

  const api = useMemo<ToastApi>(
    () => ({
      success: (message: string) => push("success", message),
      error: (message: string) => push("error", message),
    }),
    [push]
  );

  return (
    <ToastContext.Provider value={api}>
      {children}
      {/* The stack ignores pointer events so it never blocks the page; each
          card re-enables them for its dismiss button. */}
      <div className="pointer-events-none fixed bottom-[20px] right-[20px] z-50 flex w-[calc(100%-40px)] max-w-[360px] flex-col gap-[10px]">
        {toasts.map((t) => (
          <ToastCard key={t.id} toast={t} onDismiss={() => dismiss(t.id)} />
        ))}
      </div>
    </ToastContext.Provider>
  );
}

const TONES = {
  success: { tile: "bg-success-tint text-success-ink", icon: "check" },
  error: { tile: "bg-danger-tint text-danger-ink", icon: "close" },
} as const;

function ToastCard({ toast, onDismiss }: { toast: Toast; onDismiss: () => void }) {
  const tone = TONES[toast.tone];
  return (
    <div
      // Errors interrupt; successes are announced politely.
      role={toast.tone === "error" ? "alert" : "status"}
      className="pointer-events-auto flex items-start gap-[12px] rounded-card border border-line bg-elevated px-[16px] py-[12px]"
    >
      <span
        aria-hidden="true"
        className={`mt-[1px] flex size-[24px] shrink-0 items-center justify-center rounded-chip ${tone.tile}`}
      >
        <Icon name={tone.icon} size="sm" />
      </span>
      <p className="min-w-0 flex-1 text-body text-ink">{toast.message}</p>
      <button
        type="button"
        onClick={onDismiss}
        aria-label="Dismiss notification"
        className="-mr-[4px] -mt-[2px] flex size-[24px] shrink-0 items-center justify-center rounded-chip text-muted transition-colors hover:bg-canvas hover:text-ink"
      >
        <Icon name="close" size="sm" />
      </button>
    </div>
  );
}
