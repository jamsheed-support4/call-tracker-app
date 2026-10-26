"use client";

import { useEffect, useState } from "react";
import { changePassword, isUnauthorized } from "@/lib/api";
import Icon from "./Icon";

const MIN_LENGTH = 8;

const inputClass =
  "w-full rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-slate-400";

// Header button that opens a modal for the logged-in admin to change their own password.
export default function ChangePasswordButton() {
  const [open, setOpen] = useState(false);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  function reset() {
    setCurrent("");
    setNext("");
    setConfirm("");
    setError(null);
  }

  function close() {
    if (saving) return;
    reset();
    setSuccess(null);
    setOpen(false);
  }

  // Esc closes the modal.
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // Inline checks, shown once the user has typed into the relevant field.
  const tooShort = next.length > 0 && next.length < MIN_LENGTH;
  const mismatch = confirm.length > 0 && next !== confirm;
  const canSubmit = current.length > 0 && next.length >= MIN_LENGTH && next === confirm && !saving;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!canSubmit) return;
    setSaving(true);
    setError(null);
    setSuccess(null);
    try {
      await changePassword(current, next);
      reset();
      setSuccess("Password changed. Use the new password next time you sign in.");
    } catch (err) {
      if (isUnauthorized(err)) return; // already redirecting to /login
      setError(err instanceof Error ? err.message : "Failed to change password");
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <button
        onClick={() => setOpen(true)}
        title="Change password"
        aria-label="Change password"
        className="flex size-[36px] items-center justify-center rounded-chip bg-subtle text-muted transition-colors hover:text-ink"
      >
        <Icon name="key" size="sm" />
      </button>

      {open && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 px-4"
          onClick={close}
        >
          <form
            onSubmit={handleSubmit}
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-labelledby="change-password-title"
            className="w-full max-w-sm rounded-xl bg-white p-6 shadow-lg ring-1 ring-slate-200"
          >
            <h2 id="change-password-title" className="mb-4 text-sm font-semibold text-slate-700">
              Change password
            </h2>
            <div className="space-y-3">
              <input
                type="password"
                placeholder="Current password"
                autoComplete="current-password"
                value={current}
                onChange={(e) => setCurrent(e.target.value)}
                autoFocus
                className={inputClass}
              />
              <div>
                <input
                  type="password"
                  placeholder={`New password (min ${MIN_LENGTH} characters)`}
                  autoComplete="new-password"
                  value={next}
                  onChange={(e) => setNext(e.target.value)}
                  className={inputClass}
                />
                {tooShort && (
                  <p className="mt-1 text-xs text-red-500">Must be at least {MIN_LENGTH} characters.</p>
                )}
              </div>
              <div>
                <input
                  type="password"
                  placeholder="Confirm new password"
                  autoComplete="new-password"
                  value={confirm}
                  onChange={(e) => setConfirm(e.target.value)}
                  className={inputClass}
                />
                {mismatch && <p className="mt-1 text-xs text-red-500">Passwords don&apos;t match.</p>}
              </div>
            </div>

            {error && <p className="mt-3 text-sm text-red-500">{error}</p>}
            {success && <p className="mt-3 text-sm text-green-600">{success}</p>}

            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={close}
                disabled={saving}
                className="rounded-lg px-4 py-2 text-sm font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100 disabled:opacity-50"
              >
                {success ? "Close" : "Cancel"}
              </button>
              <button
                type="submit"
                disabled={!canSubmit}
                className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
              >
                {saving ? "Saving…" : "Change password"}
              </button>
            </div>
          </form>
        </div>
      )}
    </>
  );
}
